"""Local Linux capture for the trusted Air panel. No URLs or shell commands from IPC."""
import asyncio
from fractions import Fraction
import json
import select
import sys
import os
from pathlib import Path
import re
import struct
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


def screen_backlogged(targets):
    # Один готовый получатель должен продолжить видеть полный поток.
    return bool(targets) and all(
        q.accepted and len(q.frames) >= 2 and
        (q.waiting_for_credit or q.frames[-1][0] - q.frames[0][0] >= 180)
        for q in targets.values()
    )


def worker(settings):
    # Один открытый дескриптор выбранного устройства/окна на весь показ.
    # При смене бюджета заменяется только локальный VP8-кодировщик.
    import av
    import runpy
    from av.filter import Graph
    geometry, kind, source, options, max_frame, *extra = settings
    modes = extra[0] if extra else None
    prism = runpy.run_path(str(Path(__file__).with_name("air_prism.py"))) if len(extra) > 1 and extra[1] else None
    exact_screen = prism["ScreenEncoder"](len(extra)>2 and extra[2], len(extra)>3 and extra[3]) if prism else None
    independent_motion = True
    width, height, _ = geometry
    control = sys.stdin.fileno()
    start = time.monotonic()
    previous = -1
    pacer = FramePacer()
    active_level = None
    defer_screen = False
    level = 0
    encoder = graph = None
    key = True
    with av.open(source, format=kind, options=options) as capture:
        for frame in capture.decode(video=0):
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
            if defer_screen and kind == "x11grab":
                # До кодирования кадр ещё не служит опорой другим изображениям.
                # Заголовок без картинки позволяет снять ожидание при освобождении очереди.
                previous = int((now-start)*1000)
                sys.stdout.buffer.write(RECORD.pack(0, previous, SKIPPED_SCREEN_FRAME))
                sys.stdout.buffer.flush()
                continue
            if active_level != level:
                encoder = av.CodecContext.create("libvpx", "w")
                encoder.width, encoder.height, encoder.pix_fmt = width, height, "yuv420p"
                encoder.time_base, encoder.framerate = Fraction(1,1000), Fraction(fps,1)
                encoder.bit_rate, encoder.gop_size, encoder.thread_count = rate, max(2, fps*2), 2
                encoder.options = {"deadline":"realtime","cpu-used":"8","lag-in-frames":"0",
                                   "maxrate":str(rate),"bufsize":str(max(4000,rate//3))}
                encoder.open()
                if modes:
                    graph = None
                active_level = level
                key = True
            if graph is None:
                graph = Graph()
                source_filter = graph.add_buffer(template=frame)
                scale = graph.add("scale", f"{width}:{height}:force_original_aspect_ratio=decrease")
                pad = graph.add("pad", f"{width}:{height}:(ow-iw)/2:(oh-ih)/2")
                fmt = graph.add("format", "pix_fmts=rgb24" if prism else "pix_fmts=yuv420p")
                sink = graph.add("buffersink")
                for a,b in ((source_filter,scale),(scale,pad),(pad,fmt),(fmt,sink)):
                    a.link_to(b)
                graph.configure()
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
            output.pts, output.time_base = previous, encoder.time_base
            output.pict_type = "I" if key else "NONE"
            for packet in encoder.encode(output):
                oversize = packet.size + (4 if prism else 0) > max_frame
                data = b"" if oversize else bytes(packet)
                if prism and not oversize:
                    data = prism["motion"](data, packet.is_keyframe)
                    independent_motion = False
                busy = oversize or time.monotonic()-now > .85/fps
                sys.stdout.buffer.write(RECORD.pack(len(data),previous,busy)+data)
                sys.stdout.buffer.flush()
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
        settings = json.dumps([geometry,kind,source,options,max_frame,modes,desc.get("codec")=="altnet-prism-1",getattr(tracks,"prism_zstd",False),getattr(tracks,"prism_tiles",False)])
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
                    tracks.put(stamp, data)
                if busy == SKIPPED_SCREEN_FRAME:
                    tracks.stages["screenSourceSkips"] += 1
                level = tracks.adapt(busy == 1)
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
    worker(json.loads(sys.argv[1]))
