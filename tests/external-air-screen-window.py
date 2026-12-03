"""Собственное синтетическое X11-окно; запуск только в частном Xvfb QA.

Никакого захвата экрана: рисуются только геометрия, текст и счётчик. EOF stdin
или ограничение 900 с закрывают именно созданное окно. Импорт ничего не открывает.
"""
import ctypes as C
import json
import os
import re
import select
import sys
import time

WIDTH, HEIGHT, FPS = 1280, 720, 30


def pattern(frame):
    # Движущиеся блоки по всей площади; простой статический текст недостаточен
    # для проверки передачи свежих кадров и поведения при ограничении сети.
    return [(x, y, 56, 32, ((x*3+frame*11) % 256 << 16) |
             ((y*5+frame*7) % 256 << 8) | ((x+y+frame*13) % 256))
            for y in range(120, HEIGHT, 40) for x in range(0, WIDTH, 64)]


def xlib():
    lib = C.CDLL('libX11.so.6')
    definitions = {
        'XOpenDisplay': (C.c_void_p, [C.c_char_p]),
        'XDefaultRootWindow': (C.c_ulong, [C.c_void_p]),
        'XCreateSimpleWindow': (C.c_ulong, [C.c_void_p, C.c_ulong, C.c_int, C.c_int,
              C.c_uint, C.c_uint, C.c_uint, C.c_ulong, C.c_ulong]),
        'XCreateGC': (C.c_void_p, [C.c_void_p, C.c_ulong, C.c_ulong, C.c_void_p]),
        'XSetForeground': (C.c_int, [C.c_void_p, C.c_void_p, C.c_ulong]),
        'XFillRectangle': (C.c_int, [C.c_void_p, C.c_ulong, C.c_void_p,
              C.c_int, C.c_int, C.c_uint, C.c_uint]),
        'XDrawString': (C.c_int, [C.c_void_p, C.c_ulong, C.c_void_p, C.c_int, C.c_int,
              C.c_char_p, C.c_int]),
        'XStoreName': (C.c_int, [C.c_void_p, C.c_ulong, C.c_char_p]),
        'XInternAtom': (C.c_ulong, [C.c_void_p, C.c_char_p, C.c_int]),
        'XChangeProperty': (C.c_int, [C.c_void_p, C.c_ulong, C.c_ulong, C.c_ulong,
              C.c_int, C.c_int, C.c_void_p, C.c_int]),
        'XMapWindow': (C.c_int, [C.c_void_p, C.c_ulong]),
        'XLowerWindow': (C.c_int, [C.c_void_p, C.c_ulong]),
        'XFlush': (C.c_int, [C.c_void_p]),
        'XFreeGC': (C.c_int, [C.c_void_p, C.c_void_p]),
        'XDestroyWindow': (C.c_int, [C.c_void_p, C.c_ulong]),
        'XCloseDisplay': (C.c_int, [C.c_void_p]),
    }
    for name, (restype, argtypes) in definitions.items():
        fn = getattr(lib, name); fn.restype = restype; fn.argtypes = argtypes
    return lib


def main():
    display = os.environ.get('DISPLAY', '')
    if not re.fullmatch(r':[0-9]+(?:\.[0-9]+)?', display):
        raise ValueError('Only a local private X display is allowed')
    import resource
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    lib = xlib(); conn = lib.XOpenDisplay(display.encode())
    if not conn:raise RuntimeError('Private X display unavailable')
    window, gc = 0, None
    try:
        root = lib.XDefaultRootWindow(conn)
        window = lib.XCreateSimpleWindow(conn, root, 80, 140, WIDTH, HEIGHT, 0, 0, 0x141820)
        if not window:raise RuntimeError('Owned window unavailable')
        lib.XStoreName(conn, window, b'AltNet synthetic selected window')
        atom, cardinal = lib.XInternAtom(conn, b'_NET_WM_PID', 0), lib.XInternAtom(conn, b'CARDINAL', 0)
        pid = C.c_ulong(os.getpid())
        lib.XChangeProperty(conn, window, atom, cardinal, 32, 0, C.byref(pid), 1)
        gc = lib.XCreateGC(conn, window, 0, None)
        if not gc:raise RuntimeError('Owned graphics context unavailable')
        lib.XMapWindow(conn, window); lib.XLowerWindow(conn, window); lib.XFlush(conn)
        print(json.dumps({'ready': True, 'pid': os.getpid(), 'window': window,
            'rootWindow': root, 'width': WIDTH, 'height': HEIGHT, 'fps': FPS}), flush=True)
        began, next_frame, frame = time.monotonic(), time.monotonic(), 0
        while time.monotonic()-began < 900:
            delay = max(0., min(next_frame-time.monotonic(), .1))
            readable, _, _ = select.select([sys.stdin.buffer], [], [], delay)
            if readable:
                # Управляющий канал не принимает команд; EOF завершает fixture.
                if not os.read(sys.stdin.fileno(), 1024):return
                raise ValueError('Unexpected fixture command')
            now = time.monotonic()
            if now < next_frame:continue
            lib.XSetForeground(conn, gc, 0x141820)
            lib.XFillRectangle(conn, window, gc, 0, 0, WIDTH, HEIGHT)
            for x, y, width, height, color in pattern(frame):
                lib.XSetForeground(conn, gc, color)
                lib.XFillRectangle(conn, window, gc, x, y, width, height)
            lib.XSetForeground(conn, gc, 0xffffff)
            for y, text in ((35, 'ALTNET | SELECTED WINDOW ONLY | 1280 x 720'),
                            (65, 'Frame %08d | 0123456789 | AaBbCcDd' % frame),
                            (95, 'The outside browser and desktop must not be shared.')):
                encoded = text.encode('ascii')
                lib.XDrawString(conn, window, gc, 24, y, encoded, len(encoded))
            lib.XFlush(conn)
            frame += 1
            next_frame = max(next_frame+1/FPS, now+1/FPS if now-next_frame > .1 else next_frame+1/FPS)
        raise TimeoutError('Owned window maximum lifetime exceeded')
    finally:
        if gc:lib.XFreeGC(conn, gc)
        if window:lib.XDestroyWindow(conn, window)
        lib.XCloseDisplay(conn)


if __name__ == '__main__':
    main()
