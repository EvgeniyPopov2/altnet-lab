"""Compare an experimental lossless screen delta with two real-time video encoders.

Ubuntu dependencies and interpretation are in docs/wiki/proekt-mediaprotokola.md.
All images are generated locally. Results are offline and exclude transport costs.
"""
import ctypes as C
import ctypes.util
import json
import statistics
import struct
import subprocess
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFont

WIDTH, HEIGHT, FPS, FRAMES = 640, 360, 10, 40
HEADER = struct.Struct('!BBHhHHHH')
ZSTD = C.CDLL(ctypes.util.find_library('zstd'))
ZSTD.ZSTD_compressBound.argtypes = [C.c_size_t]
ZSTD.ZSTD_compressBound.restype = C.c_size_t
ZSTD.ZSTD_compress.argtypes = [C.c_void_p, C.c_size_t, C.c_void_p, C.c_size_t, C.c_int]
ZSTD.ZSTD_compress.restype = C.c_size_t
ZSTD.ZSTD_decompress.argtypes = [C.c_void_p, C.c_size_t, C.c_void_p, C.c_size_t]
ZSTD.ZSTD_decompress.restype = C.c_size_t
ZSTD.ZSTD_isError.argtypes = [C.c_size_t]
ZSTD.ZSTD_isError.restype = C.c_uint


def compress(raw):
    buf = C.create_string_buffer(ZSTD.ZSTD_compressBound(len(raw)))
    n = ZSTD.ZSTD_compress(buf, len(buf), raw, len(raw), 1)
    if ZSTD.ZSTD_isError(n):
        raise ValueError('compression failed')
    return buf.raw[:n]


def decompress(payload, expected):
    assert 0 < expected <= WIDTH * HEIGHT * 3
    buf = C.create_string_buffer(expected)
    n = ZSTD.ZSTD_decompress(buf, expected, payload, len(payload))
    if n != expected:
        raise ValueError('invalid decompressed size')
    return buf.raw


def shift(base, dy):
    if not dy:
        return base
    out = np.zeros_like(base)
    if dy > 0:
        out[dy:] = base[:-dy]
    else:
        out[:dy] = base[-dy:]
    return out


def encode(number, frame, last):
    if number % 20 == 0:
        return HEADER.pack(1, 0, number, 0, 0, 0, WIDTH, HEIGHT) + compress(frame.tobytes())
    # Sample the interior before doing a full exact comparison of the best reference.
    rows = np.arange(16, HEIGHT - 16, 8)
    def error(offset):
        return np.count_nonzero(frame[rows, ::8] != last[rows-offset, ::8])
    dy = min((0, -4, 4, -8, 8), key=error)
    base = shift(last, dy)
    different = (base != frame).any(axis=2)
    ys = np.flatnonzero(different.any(axis=1))
    xs = np.flatnonzero(different.any(axis=0))
    if not len(xs):
        return HEADER.pack(0, 0, number, dy, 0, 0, 0, 0)
    x, y = int(xs[0]), int(ys[0])
    x1, y1 = int(xs[-1])+1, int(ys[-1])+1
    pixels = frame[y:y1, x:x1]
    direct = compress(pixels.tobytes())
    residual = compress((pixels ^ base[y:y1, x:x1]).tobytes())
    mode, data = min(((1, direct), (2, residual)), key=lambda pair: len(pair[1]))
    return HEADER.pack(mode, 0, number, dy, x, y, x1-x, y1-y) + data


def decode(packet, last_number, last):
    mode, reserved, number, dy, x, y, width, height = HEADER.unpack_from(packet)
    payload = packet[HEADER.size:]
    if reserved or abs(dy) > 8:
        raise ValueError('invalid reference')
    if number % 20 == 0:
        if (mode, dy, x, y, width, height) != (1, 0, 0, 0, WIDTH, HEIGHT):
            raise ValueError('invalid keyframe')
    elif last is None or last_number is None or number != last_number + 1:
        raise ValueError('missing reference')
    base = np.zeros((HEIGHT, WIDTH, 3), dtype=np.uint8) if last is None else shift(last, dy).copy()
    if mode == 0 and not (width or height or x or y or payload):
        return base
    if mode not in (1, 2) or not width or not height or x + width > WIDTH or y + height > HEIGHT:
        raise ValueError('invalid rectangle')
    pixels = np.frombuffer(decompress(payload, width*height*3), np.uint8).reshape(height, width, 3)
    rect = base[y:y+height, x:x+width]
    if mode == 1:
        rect[:] = pixels
    else:
        rect ^= pixels
    return base


def images(case):
    font = ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf', 15)
    page = Image.new('RGB', (WIDTH, HEIGHT + FRAMES * 4), '#192330')
    draw = ImageDraw.Draw(page)
    for i, y in enumerate(range(8, page.height - 16, 25)):
        draw.text((14, y), f'{i+1:02d}   AltNet / Notes    Секция {i+1}     node1  {i*i:04d}', font=font, fill=['#e3e9ee','#92cdca','#ded8ae'][i%3])
    xx, yy = np.meshgrid(np.arange(WIDTH), np.arange(HEIGHT))
    for n in range(FRAMES):
        if case == 'motion':
            yield np.stack(((xx+n*3)%256,(yy+n*4)%256,((xx//2+yy//2+n*5)%256)), axis=-1).astype(np.uint8)
        else:
            top = n*4 if case == 'scroll' else 0
            im = page.crop((0, top, WIDTH, top+HEIGHT))
            if case == 'editor':
                edit = ImageDraw.Draw(im)
                edit.rectangle((10,HEIGHT-29,WIDTH-10,HEIGHT-2), fill='#263747')
                edit.text((16,HEIGHT-27), 'Сообщение: '+('Передаю данные в Эфир. '*2)[:n]+'|',font=font,fill='white')
            yield np.array(im)


def trial(case):
    frames = list(images(case))
    raw = b''.join(f.tobytes() for f in frames)
    total = 0
    enc, dec = [], []
    base = last = None
    for number, frame in enumerate(frames):
        start = time.perf_counter()
        packet = encode(number, frame, last)
        enc.append(time.perf_counter()-start)
        start = time.perf_counter()
        base = decode(packet, number - 1 if number else None, base)
        dec.append(time.perf_counter()-start)
        assert np.array_equal(frame, base)
        total += len(packet)
        last = frame
    seconds=len(frames)/FPS
    out = {'rect': {'kbps': round(total*8/seconds/1000,1), 'p95EncodeMs': round(np.percentile(enc,95)*1000,2),'p95DecodeMs': round(np.percentile(dec,95)*1000,2),'exactFrames':len(frames)}}
    for simple, codec, tuning in [('vp8','libvpx',['-deadline','realtime','-cpu-used','8']),
                                ('av1','libaom-av1',['-usage','realtime','-cpu-used','8'])]:
        # Same fixed quantizer number in different codecs does not imply equal quality.
        pre=['ffmpeg','-hide_banner','-loglevel','error','-filter_threads','1']
        cmd=pre+['-f','rawvideo','-pix_fmt','rgb24','-s',f'{WIDTH}x{HEIGHT}','-r',str(FPS),'-i','pipe:0','-c:v',codec,*tuning,'-threads','1','-lag-in-frames','0','-auto-alt-ref','0','-g','20','-crf','30','-b:v','400k','-pix_fmt','yuv420p','-f','ivf','pipe:1']
        start=time.perf_counter()
        data=subprocess.run(cmd,input=raw,stdout=subprocess.PIPE,check=True,timeout=100).stdout
        encode_sec=time.perf_counter()-start
        result=subprocess.run(pre+['-threads','1','-f','ivf','-i','pipe:0','-f','rawvideo','-pix_fmt','rgb24','pipe:1'],input=data,stdout=subprocess.PIPE,check=True,timeout=90).stdout
        assert len(result)==len(raw)
        decoded=np.frombuffer(result,np.uint8).reshape(FRAMES,HEIGHT,WIDTH,3)
        err=[np.mean(np.abs(a.astype(np.int16)-b)) for a,b in zip(frames,decoded)]
        out[simple]={'kbps':round(len(data)*8/seconds/1000,1),'meanRgbAbsError':round(statistics.mean(err),3),'offlineEncodeFps':round(len(frames)/encode_sec,1),'decodedFrames':len(decoded)}
    return out


def check_missing_reference():
    frames = iter(images('editor'))
    last = next(frames)
    first = encode(0, last, None)
    reference = decode(first, None, None)
    for n in range(1, 21):
        current = next(frames)
        packet = encode(n, current, last)
        if n == 2:
            try:
                decode(packet, 0, reference)
            except ValueError as exc:
                assert str(exc) == 'missing reference'
            else:
                raise AssertionError('accepted a delta after a lost frame')
        if n == 20:
            assert np.array_equal(decode(packet, 0, reference), current)
        last = current


if __name__ == '__main__':
    check_missing_reference()
    print(json.dumps({s:trial(s) for s in ('editor','scroll','motion')}))
