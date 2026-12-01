"""Local Linux capture for the trusted Air panel. No URLs or shell commands from IPC."""
import asyncio
import math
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


async def run(tracks, desc, geometry, camera, device, max_frame):
    width,height,fps=geometry
    try:
        if desc["source"]=="camera":
            args=camera(device)
            index=args.index("-i")
            args=args[:index]+["-framerate",str(fps),"-video_size",f"{width}x{height}"]+args[index:]
        else:
            args=["/usr/bin/ffmpeg","-nostdin","-loglevel","error",*await screen_input(fps)]
        target=math.ceil(width*height*fps*.05)
        vf=f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2"
        # Passthrough timestamps prevent duplicated pictures when a camera runs slowly.
        args += ["-an","-vf",vf,"-vsync","vfr","-c:v","libvpx","-pix_fmt","yuv420p",
                 "-deadline","realtime","-cpu-used","8","-lag-in-frames","0","-threads","2",
                 "-g",str(fps),"-b:v",str(target),"-maxrate",str(target),"-bufsize",str(target//3),
                 "-f","ivf","pipe:1"]
        if tracks.local is not desc: return
        proc=await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
        try:
            header=await asyncio.wait_for(proc.stdout.readexactly(32),10)
            if header[:4]!=b"DKIF" or header[8:12]!=b"VP80" or struct.unpack_from("<HH",header,12)!=(width,height):
                raise ValueError("Источник не поддерживает выбранный режим.")
            rate,scale=struct.unpack_from("<II",header,16)
            if not rate or not scale: raise ValueError("Некорректные часы видео.")
            first=None
            while tracks.local is desc:
                h=await asyncio.wait_for(proc.stdout.readexactly(12),8)
                size,pts=struct.unpack("<IQ",h)
                if not 3<size<=max_frame:
                    raise ValueError("Кадр превысил лимит. Выберите меньшее разрешение.")
                data=await asyncio.wait_for(proc.stdout.readexactly(size),4)
                if first is None: first=pts
                if time.monotonic()-tracks.last_poll>4:
                    raise ValueError("Панель звонка закрыта.")
                stamp=(pts-first)*1000*scale//rate
                if stamp>tracks.last_stamp:
                    tracks.put(stamp,data)
        finally:
            await terminate(proc)
    except (OSError, ValueError, asyncio.TimeoutError, asyncio.IncompleteReadError) as exc:
        if tracks.local is desc:
            tracks.stop()
            tracks.error=str(exc) if isinstance(exc,ValueError) else "Источник видео недоступен. Проверьте устройство и выбранную частоту."

