"""Local Linux capture for the trusted Air panel. No URLs or shell commands from IPC."""
import asyncio
import errno
import gc
from fractions import Fraction
import json
import select
import sys
import os
from pathlib import Path
import re
import struct
import stat
import subprocess
import time


def display_name():
    value = os.environ.get("DISPLAY", "")
    if os.environ.get("XDG_SESSION_TYPE") != "wayland" and re.fullmatch(r":[0-9]+(?:\.[0-9]+)?", value):
        return value
    return None


def capabilities():
    ffmpeg = os.access("/usr/bin/ffmpeg", os.X_OK)
    return {"camera": ffmpeg, "screen": bool(ffmpeg and display_name() and
            all(os.access("/usr/bin/"+p, os.X_OK) for p in ("zenity", "xwininfo")))}


async def terminate(proc):
    if proc.returncode is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
    await proc.communicate()


async def selection(args):
    proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, env={**os.environ, "LC_ALL":"C.UTF-8"})
    try:
        data, _ = await asyncio.wait_for(proc.communicate(), 90)
        if proc.returncode or len(data)>8192:
            raise ValueError("Выбор окна отменён.")
        return data
    finally:
        await terminate(proc)


async def screen_input(fps):
    display = display_name()
    if not capabilities()["screen"]:
        raise ValueError("Для показа экрана здесь требуется сеанс X11 с выбором источника.")
    choice = await selection(["/usr/bin/zenity", "--list", "--title=Что показать участникам Эфира?",
        "--text=Выберите окно или подтвердите показ всего экрана.", "--hide-column=1",
        "--print-column=1", "--column=ID", "--column=Источник", "window", "Выбрать окно щелчком", "desktop", "Весь экран"])
    args = ["-f","x11grab","-draw_mouse","1","-framerate",str(fps)]
    if choice.strip() == b"window":
        info = await selection(["/usr/bin/xwininfo","-display",display,"-int"])
        match = re.search(rb"(?m)^xwininfo: Window id: ([0-9]+)\b", info)
        if not match or int(match[1]) <= 0:
            raise ValueError("Окно не выбрано.")
        args += ["-window_id", match[1].decode("ascii")]
    elif choice.strip() != b"desktop":
        raise ValueError("Выбор экрана отменён.")
    return args + ["-i", display]


# Внутренний канал от изолированного процесса захвата: размер, время кадра, занятость.
RECORD = struct.Struct("!IIB")
FPS_LIMIT = (60, 20, 10, 4, 1)
RATE_FACTOR = (1., .48, .19, .065, .012)


def budget(geometry, level):
    width, height, maximum = geometry
    return min(maximum, FPS_LIMIT[level]), max(12000, round(width*height*maximum*.05*RATE_FACTOR[level]))


class FramePacer:
    """Выбирает свежие кадры источника по часам выбранного режима."""
    def __init__(self):
        self.fps = None
        self.last = None
        self.deadline = 0.

    def accept(self, now, fps):
        period = 1 / fps
        if fps != self.fps:
            self.deadline = now if self.last is None else self.last + period
            self.fps = fps
        # Небольшой разброс времени захвата допустим у границы интервала.
        earliest = self.deadline if self.last is None else max(self.deadline, self.last + period / 2)
        if now + min(.002, period * .05) < earliest:
            return False
        if now - self.deadline >= period:
            # После паузы начинаем с текущего кадра, без накопленного долга.
            self.deadline = now + period
        else:
            self.deadline += period
        self.last = now
        return True


# Сообщения остаются в локальном канале между захватом и доверенной панелью.
DEFER_SCREEN = 16
SKIPPED_SCREEN_FRAME = 2
HARDWARE_FRAME = 4
HARDWARE_FALLBACK = 8


def screen_backlogged(targets):
    # Один готовый получатель должен продолжить видеть полный поток.
    return bool(targets) and all(
        q.accepted and len(q.frames) >= 2 and
        (q.waiting_for_credit or q.frames[-1][0] - q.frames[0][0] >= 180)
        for q in targets.values()
    )


def render_devices():
    for path in sorted(Path("/dev/dri").glob("renderD[0-9]*")):
        try:
            if re.fullmatch(r"renderD[0-9]+", path.name) and stat.S_ISCHR(path.lstat().st_mode) and os.access(path, os.R_OK | os.W_OK):
                yield path
        except OSError:
            continue


class HardwareVP8:
    """One bounded, low-delay IVF stream. Its first real camera picture must decode."""

    def __init__(self, device, width, height, fps, rate):
        self.width, self.height = width, height
        self.first = True
        args = ["/usr/bin/ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
                "-vaapi_device", str(device), "-f", "rawvideo", "-pixel_format", "yuv420p",
                "-video_size", f"{width}x{height}", "-framerate", str(fps), "-probesize", "32",
                "-analyzeduration", "0", "-i", "pipe:0", "-an", "-vf", "format=nv12,hwupload",
                "-c:v", "vp8_vaapi", "-async_depth", "1", "-bf", "0", "-g", str(2 * fps),
                "-b:v", str(rate), "-maxrate", str(rate), "-bufsize", str(max(4000,rate//3)),
                "-flush_packets", "1", "-f", "ivf", "pipe:1"]
        self.process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, bufsize=0, close_fds=True)
        for pipe in (self.process.stdin, self.process.stdout):
            os.set_blocking(pipe.fileno(), False)

    def close(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.stdin.close()
        self.process.stdout.close()
        self.process.wait()

    def encode(self, frame, limit):
        import av
        deadline = time.monotonic() + (1.2 if self.first else .30)
        inp, out = self.process.stdin.fileno(), self.process.stdout.fileno()
        def read(size):
            data = bytearray()
            while len(data) < size:
                if not select.select([out], [], [], max(0., deadline-time.monotonic()))[0]:
                    raise TimeoutError("VP8 hardware output")
                chunk = os.read(out, size-len(data))
                if not chunk:
                    raise OSError("VP8 hardware encoder closed")
                data.extend(chunk)
            return bytes(data)
        raw = memoryview(frame.to_ndarray(format="yuv420p")).cast("B")
        while raw:
            if not select.select([], [inp], [], max(0.,deadline-time.monotonic()))[1]:
                raise TimeoutError("VP8 hardware input")
            raw = raw[os.write(inp, raw[:65536]):]
        if self.first:
            header = read(32)
            if header[:4] != b"DKIF" or header[8:12] != b"VP80" or struct.unpack_from("<HH",header,12) != (self.width,self.height):
                raise ValueError("Invalid VP8 IVF stream")
        size, _ = struct.unpack("<IQ", read(12))
        if not 0 < size <= limit:
            raise ValueError("VP8 hardware packet exceeds track budget")
        data = read(size)
        key = not data[0] & 1
        if self.first:
            if not key:
                raise ValueError("Hardware encoder did not produce a keyframe")
            decoder = av.CodecContext.create("vp8","r")
            decoded = decoder.decode(av.Packet(data))
            if len(decoded) != 1 or (decoded[0].width, decoded[0].height) != (self.width,self.height):
                raise ValueError("Hardware keyframe did not decode at negotiated size")
        self.first = False
        return data


def open_capture(opener, kind, source, options, fps):
    if kind == "video4linux2":
        try:
            return opener(source, format=kind, options={**options, "framerate": str(fps)})
        except (ValueError, OSError) as exc:
            if abs(getattr(exc, "errno", 0) or 0) not in (errno.EINVAL, errno.ERANGE, errno.ENOTSUP, errno.ENOSYS):
                raise
            # Some drivers expose only their default sampling rate.
    return opener(source, format=kind, options=options)


def capture_graph(frame, width, height, prism=False):
    # Контексты держат ссылку на Graph. Их локальные ссылки не должны
    # переживать построение графа и удерживать прежний пул потоков.
    from av.filter import Graph
    graph = Graph()
    source_filter = graph.add_buffer(template=frame)
    scale = graph.add("scale", f"{width}:{height}:force_original_aspect_ratio=decrease")
    pad = graph.add("pad", f"{width}:{height}:(ow-iw)/2:(oh-ih)/2")
    fmt = graph.add("format", "pix_fmts=rgb24" if prism else "pix_fmts=yuv420p")
    sink = graph.add("buffersink")
    for a,b in ((source_filter,scale),(scale,pad),(pad,fmt),(fmt,sink)):
        a.link_to(b)
    graph.configure()
    return graph


def worker(settings):
    # Один открытый дескриптор выбранного устройства/окна на весь показ.
    # При смене бюджета заменяется только локальный VP8-кодировщик.
    import av
    import runpy
    geometry, kind, source, options, max_frame, *extra = settings
    modes = extra[0] if extra else None
    prism = runpy.run_path(str(Path(__file__).with_name("air_prism.py"))) if len(extra) > 1 and extra[1] else None
    exact_screen = prism["ScreenEncoder"](len(extra)>2 and extra[2], len(extra)>3 and extra[3]) if prism else None
    independent_motion = True
    qa_trace = None
    if kind == "video4linux2" and os.environ.get("ALTNET_AIR_TRACE") == "1" and os.environ.get("ALTNET_AIR_CAMERA_TRACE") == "1":
        qa_trace = runpy.run_path(str(Path(__file__).with_name("air_audio_trace.py")))["get_trace"]("capture")
    qa_camera = getattr(qa_trace, "camera", None)
    qa_epoch = qa_camera.stream("capture", 3) if qa_camera else 0
    width, height, _ = geometry
    control = sys.stdin.fileno()
    start = time.monotonic()
    previous = -1
    pacer = FramePacer()
    active_level = None
    defer_screen = False
    level = extra[4] if len(extra) > 4 else 0
    if type(level) is not int or not 0 <= level < 5 or (modes and level >= len(modes)):
        raise ValueError("Некорректная начальная ступень захвата.")
    encoder = graph = None
    key = True
    devices = iter(render_devices()) if kind == "video4linux2" else iter(())
    device = next(devices, None)
    hardware = None
    from contextlib import ExitStack
    with ExitStack() as stack:
        stack.callback(lambda: hardware.close() if hardware is not None else None)
        capture = stack.enter_context(open_capture(av.open, kind, source, options, geometry[2]))
        for frame in capture.decode(video=0):
            if qa_trace is not None:
                qa_trace.poll()
            if select.select([control], [], [], 0)[0]:
                commands = os.read(control, 256)
                if not commands:
                    return
                level = commands[-1] & 7
                defer_screen = bool(commands[-1] & DEFER_SCREEN)
                key |= any(b & 8 for b in commands)
            now = time.monotonic()
            if modes:
                width,height,fps,rate=modes[level]
            else:
                fps, rate = budget(geometry, level)
            if int((now-start)*1000) <= previous or not pacer.accept(now, fps):
                continue
            if qa_camera:
                qa_camera.point("captureAccepted", qa_epoch, int((now-start)*1000), 0, level, width, height, fps)
            if defer_screen and kind == "x11grab":
                # До кодирования кадр ещё не служит опорой другим изображениям.
                # Заголовок без картинки позволяет снять ожидание при освобождении очереди.
                previous = int((now-start)*1000)
                sys.stdout.buffer.write(RECORD.pack(0, previous, SKIPPED_SCREEN_FRAME))
                sys.stdout.buffer.flush()
                continue
            if active_level != level:
                if hardware is not None:
                    hardware.close()
                    hardware = None
                encoder = None
                if modes and graph is not None:
                    graph = None
                    # В PyAV Graph и FilterContext образуют цикл. Освобождаем
                    # старый пул только при смене режима, а не на каждом кадре.
                    gc.collect()
                active_level = level
                key = True
            if graph is None:
                graph = capture_graph(frame, width, height, prism is not None)
            graph.push(frame)
            output = graph.pull()
            previous = int((now-start)*1000)
            if exact_screen:
                if exact_screen.previous is not None or previous >= exact_screen.next_probe or key:
                    record = exact_screen.choose(output.to_ndarray(format="rgb24"), previous, key, rate, fps, max_frame)
                    if record is not None:
                        busy = time.monotonic()-now > .85/fps
                        sys.stdout.buffer.write(RECORD.pack(len(record), previous, busy)+record)
                        sys.stdout.buffer.flush()
                        independent_motion, key = True, False
                        continue
                output = output.reformat(format="yuv420p")
                key |= independent_motion
            fallback = False
            if device is not None:
                try:
                    if hardware is None or (key and not hardware.first):
                        if hardware is not None:
                            hardware.close()
                            hardware = None
                        hardware = HardwareVP8(device, width, height, fps, rate)
                    if qa_camera:
                        qa_camera.point("encodeBegin", qa_epoch, previous, 0, 1, level)
                    data = hardware.encode(output, max_frame)
                    if qa_camera:
                        qa_camera.point("encodeEnd", qa_epoch, previous, len(data), 1, level)
                except (OSError, ValueError, RuntimeError, EOFError):
                    if hardware is not None:
                        hardware.close()
                        hardware = None
                    device = next(devices, None)
                    fallback = True
                    if qa_camera:
                        qa_camera.point("hardwareFallback", qa_epoch, previous)
                    key = True
                    encoder = None
                else:
                    busy = time.monotonic()-now > .85/fps
                    sys.stdout.buffer.write(RECORD.pack(len(data),previous,HARDWARE_FRAME | busy)+data)
                    sys.stdout.buffer.flush()
                    if qa_camera:
                        qa_camera.point("captureFlushed", qa_epoch, previous, len(data), 1, level)
                    key = False
                    continue
            if encoder is None:
                encoder = av.CodecContext.create("libvpx", "w")
                encoder.width, encoder.height, encoder.pix_fmt = width, height, "yuv420p"
                encoder.time_base, encoder.framerate = Fraction(1,1000), Fraction(fps,1)
                encoder.bit_rate, encoder.gop_size, encoder.thread_count = rate, max(2, fps*2), 2
                encoder.options = {"deadline":"realtime","cpu-used":"8","lag-in-frames":"0",
                                   "maxrate":str(rate),"bufsize":str(max(4000,rate//3))}
                encoder.open()
            output.pts, output.time_base = previous, encoder.time_base
            output.pict_type = "I" if key else "NONE"
            if qa_camera:
                qa_camera.point("encodeBegin", qa_epoch, previous, 0, 0, level)
            for packet in encoder.encode(output):
                if qa_camera:
                    qa_camera.point("encodeEnd", qa_epoch, previous, min(packet.size, max_frame), 0, level, int(packet.size > max_frame))
                oversize = packet.size + (4 if prism else 0) > max_frame
                data = b"" if oversize else bytes(packet)
                if prism and not oversize:
                    data = prism["motion"](data, packet.is_keyframe)
                    independent_motion = False
                busy = oversize or time.monotonic()-now > .85/fps
                flags = busy | (HARDWARE_FALLBACK if fallback else 0)
                sys.stdout.buffer.write(RECORD.pack(len(data),previous,flags)+data)
                sys.stdout.buffer.flush()
                if qa_camera:
                    qa_camera.point("captureFlushed", qa_epoch, previous, len(data), 0, level)
                key = oversize


async def run(tracks, desc, geometry, camera, device, max_frame, approved_screen=None, modes=None):
    try:
        if desc["source"] == "camera":
            args = camera(device)
            kind, source, options = "video4linux2", args[args.index("-i")+1], {}
        else:
            args = list(approved_screen) if approved_screen is not None else await screen_input(geometry[2])
            args[args.index("-framerate")+1] = str(geometry[2])
            kind, source, options = "x11grab", args[-1], dict(zip(args[2:-2:2],args[3:-2:2]))
            options = {k.lstrip("-"):v for k,v in options.items()}
        if tracks.local is not desc:
            return
        settings = json.dumps([geometry,kind,source,options,max_frame,modes,desc.get("codec")=="altnet-prism-1",getattr(tracks,"prism_zstd",False),getattr(tracks,"prism_tiles",False),tracks.quality.level])
        qa_context = getattr(tracks, "_camera_context", None)
        qa_camera, qa_epoch = qa_context(desc, 1) if qa_context else (None, 0)
        proc = await asyncio.create_subprocess_exec(sys.executable,"-IB",str(Path(__file__).resolve()),settings,
            stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
        try:
            last_command = None
            while tracks.local is desc:
                header = await asyncio.wait_for(proc.stdout.readexactly(RECORD.size), 10)
                size, stamp, busy = RECORD.unpack(header)
                if size > max_frame or time.monotonic()-tracks.last_poll > 4:
                    raise ValueError("Показ остановлен. Проверьте панель звонка.")
                if size:
                    data = await asyncio.wait_for(proc.stdout.readexactly(size), 4)
                    if qa_camera:
                        qa_camera.point("parentIngress", qa_epoch, stamp, size, busy)
                    tracks.put(stamp, data)
                if busy == SKIPPED_SCREEN_FRAME:
                    tracks.stages["screenSourceSkips"] += 1
                if busy & HARDWARE_FRAME:
                    tracks.stages["cameraHardwareFrames"] += 1
                if busy & HARDWARE_FALLBACK:
                    tracks.stages["cameraHardwareFallbacks"] += 1
                level = tracks.adapt(bool(busy & 1))
                request_key = any(q.need_key for q in tracks.targets.values())
                command = level | (8 if request_key else 0)
                if desc["source"] == "screen" and desc.get("v", 1) >= 3 and screen_backlogged(tracks.targets):
                    command |= DEFER_SCREEN
                if command != last_command:
                    proc.stdin.write(bytes([command]))
                    await proc.stdin.drain()
                    last_command = command
        finally:
            await terminate(proc)
    except (OSError, ValueError, asyncio.TimeoutError, asyncio.IncompleteReadError) as exc:
        if tracks.local is desc:
            tracks.stop()
            tracks.error=str(exc) if isinstance(exc,ValueError) else "Источник видео недоступен. Проверьте выбранное устройство."


if __name__ == "__main__":
    # Видео уступает процессор голосу. Меняем только дочерний процесс,
    # до создания потоков кодека; уже пониженный приоритет сохраняем.
    current_nice = os.nice(0)
    if current_nice < 5:
        os.nice(5 - current_nice)
    worker(json.loads(sys.argv[1]))
