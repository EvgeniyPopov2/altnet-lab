"""AltNet Призма 1. Поток экрана в аутентифицированной комнате «Эфира»."""
import struct
import zlib

MAGIC = b"AP\x01"
ANCHOR = 0xffffffff
MEDIA = struct.Struct("!3sB")
REGION = struct.Struct("!HHIhHHHH")
MOTION_KEY, MOTION_DELTA, EXACT_KEY, EXACT_DELTA = range(4)
LEFT_KEY, LEFT_DELTA, UP_KEY, UP_DELTA = range(4,8)
XOR_DELTA = 9
TILE_DELTA = 10
TILE = 8
MAX_TILES = 512
KEYS = (EXACT_KEY, LEFT_KEY, UP_KEY)
EXACT = (*KEYS, EXACT_DELTA, LEFT_DELTA, UP_DELTA, XOR_DELTA, TILE_DELTA)


# Альтернативный энтропийный кодер. Вызов происходит только на доверенной Ubuntu;
# длина одного кадра, ожидаемый размер результата и рабочая память ограничены.
import ctypes
import ctypes.util
from functools import lru_cache


@lru_cache(maxsize=1)
def _zstd():
    c = ctypes
    name = c.util.find_library("zstd")
    if not name:
        return None
    try:
        lib = c.CDLL(name)
        for func, args, result in (
                ("ZSTD_compressBound",[c.c_size_t],c.c_size_t),
                ("ZSTD_compress",[c.c_void_p,c.c_size_t,c.c_void_p,c.c_size_t,c.c_int],c.c_size_t),
                ("ZSTD_decompress",[c.c_void_p,c.c_size_t,c.c_void_p,c.c_size_t],c.c_size_t),
                ("ZSTD_getFrameContentSize",[c.c_void_p,c.c_size_t],c.c_ulonglong),
                ("ZSTD_findFrameCompressedSize",[c.c_void_p,c.c_size_t],c.c_size_t),
                ("ZSTD_isError",[c.c_size_t],c.c_uint)):
            routine = getattr(lib,func)
            routine.argtypes, routine.restype = args,result
        return lib
    except (AttributeError,OSError):
        return None


def zstd_pack(raw):
    lib = _zstd()
    if not lib:
        return None
    output = ctypes.create_string_buffer(lib.ZSTD_compressBound(len(raw)))
    n = lib.ZSTD_compress(output,len(output),raw,len(raw),1)
    if lib.ZSTD_isError(n):
        raise ValueError("Ошибка сжатия области.")
    return ctypes.string_at(output,n)


def zstd_read(data, expected):
    lib = _zstd()
    if not lib or not 0 < expected <= 1920*1080*3 or not data:
        raise ValueError("Неподдерживаемая область Zstandard.")
    if lib.ZSTD_getFrameContentSize(data,len(data))!=expected or lib.ZSTD_findFrameCompressedSize(data,len(data))!=len(data):
        raise ValueError("Неверная длина записи Zstandard.")
    output = ctypes.create_string_buffer(expected)
    n = lib.ZSTD_decompress(output,expected,data,len(data))
    if n!=expected or lib.ZSTD_isError(n):
        raise ValueError("Неполный кадр Zstandard.")
    return output.raw


def sparse_payload(residual, changed):
    """Упаковывает только изменившиеся плитки ограниченной разреженной области."""
    import numpy as np
    h, w = changed.shape
    if changed.size < 512 or np.count_nonzero(changed) * 8 > changed.size:
        return None
    ys = np.arange(0, h, TILE)
    xs = np.arange(0, w, TILE)
    occupied = np.logical_or.reduceat(np.logical_or.reduceat(changed, ys, axis=0), xs, axis=1)
    rows, cols = np.nonzero(occupied)
    count = len(rows)
    if not 1 <= count <= MAX_TILES or count*TILE*TILE >= changed.size:
        return None
    indices = (rows * len(xs) + cols).astype(">u2")
    y = rows[:,None,None]*TILE + np.arange(TILE)[None,:,None]
    x = cols[:,None,None]*TILE + np.arange(TILE)[None,None,:]
    blocks = residual[np.minimum(y,h-1),np.minimum(x,w-1)]
    blocks[(y>=h) | (x>=w)] = 0
    packed = zstd_pack(indices.tobytes() + blocks.tobytes())
    return struct.pack("!H", count) + packed if packed is not None else None


def expand_sparse(data, width, height):
    import numpy as np
    if len(data) < 3:
        raise ValueError("Неполный список плиток.")
    count, = struct.unpack_from("!H", data)
    cols, rows = (width+TILE-1)//TILE, (height+TILE-1)//TILE
    if not 1 <= count <= min(MAX_TILES, cols*rows):
        raise ValueError("Некорректное число плиток.")
    raw = zstd_read(data[2:], count*(2 + TILE*TILE*3))
    ids = np.frombuffer(raw, dtype=">u2", count=count).astype(np.int32)
    if ids[-1] >= cols*rows or np.any(ids[1:] <= ids[:-1]):
        raise ValueError("Индексы плиток вне порядка или размера области.")
    blocks = np.frombuffer(raw, np.uint8, offset=2*count).reshape(count,TILE,TILE,3)
    surface = np.zeros((rows*TILE,cols*TILE,3), dtype=np.uint8)
    tiles = surface.reshape(rows,TILE,cols,TILE,3).transpose(0,2,1,3,4)
    tiles[ids//cols,ids%cols] = blocks
    if np.any(surface[height:]) or np.any(surface[:height,width:]):
        raise ValueError("Данные вне границы области.")
    return surface[:height,:width].tobytes()


def panel_record(data, sizes, limit):
    """В локальном IPC тот же прямоугольник передаётся в поддерживаемом браузером DEFLATE."""
    if len(data) >= 4 and data[3] == TILE_DELTA:
        raise ValueError("Плитки требуют записи Zstandard.")
    if len(data)<4 or not data[3]&128:
        return data
    inspect_record(data,sizes,lambda _:False)
    _,_,_,_,_,_,w,h = REGION.unpack_from(data,MEDIA.size)
    offset = MEDIA.size+REGION.size
    kind = data[3] & 127
    if kind == TILE_DELTA:
        raw = expand_sparse(data[offset:],w,h)
        kind = XOR_DELTA
    else:
        raw = zstd_read(data[offset:],w*h*3)
    payload = zlib.compress(raw,1)
    if offset+len(payload)>limit:
        raise ValueError("Превышен размер кадра панели.")
    return data[:3]+bytes([kind])+data[4:offset]+payload


def inspect_record(data, sizes, vp8_key):
    if len(data) <= MEDIA.size:
        raise ValueError("Короткая запись Призмы.")
    magic, flags = MEDIA.unpack_from(data)
    kind = flags & 127
    if magic != MAGIC or kind not in (*EXACT, MOTION_KEY, MOTION_DELTA) or (flags & 128 and kind not in EXACT):
        raise ValueError("Неизвестный формат Призмы.")
    if kind in (MOTION_KEY, MOTION_DELTA):
        if vp8_key(data[MEDIA.size:]) != (kind == MOTION_KEY):
            raise ValueError("Не совпадает тип кадра движения.")
        return kind == MOTION_KEY
    if len(data) < MEDIA.size + REGION.size:
        raise ValueError("Неполная область экрана.")
    width, height, reference, dy, x, y, rw, rh = REGION.unpack_from(data, MEDIA.size)
    has_pixels = len(data) > MEDIA.size + REGION.size
    if ((width, height) not in sizes or abs(dy) > 32 or abs(dy) >= height
            or x + rw > width or y + rh > height or bool(rw) != bool(rh)
            or has_pixels != bool(rw) or (not rw and (x or y or flags & 128))):
        raise ValueError("Область за пределами экрана.")
    if kind == TILE_DELTA and (not rw or not flags & 128):
        raise ValueError("Плитки требуют непустой записи Zstandard.")
    if kind in KEYS:
        if (reference, dy, x, y, rw, rh) != (ANCHOR, 0, 0, 0, width, height):
            raise ValueError("Неполный опорный кадр.")
    elif reference == ANCHOR:
        raise ValueError("Неизвестная опора.")
    return kind in KEYS


def motion(data, key):
    return MEDIA.pack(MAGIC, MOTION_KEY if key else MOTION_DELTA) + data


def shifted(rgb, dy):
    import numpy as np
    if not dy:
        return rgb
    dest = np.zeros_like(rgb)
    if dy > 0:
        dest[dy:] = rgb[:-dy]
    else:
        dest[:dy] = rgb[-dy:]
    return dest


def exact(rgb, stamp, previous=None, reference=ANCHOR, zstd_limit=0, allow_tiles=False):
    """RGB8 после захвата в выбранном разрешении. Самостоятельная запись или точная дельта."""
    import numpy as np
    height, width, channels = rgb.shape
    if (channels != 3 or rgb.dtype != np.uint8 or not 1 <= width <= 1920
            or not 1 <= height <= 1080 or not 0 <= stamp < ANCHOR):
        raise ValueError("Неподдерживаемая поверхность.")
    kind = EXACT_KEY
    x = y = dy = 0
    rw, rh = width, height
    pixels = rgb
    if previous is not None:
        if previous.shape != rgb.shape or not 0 <= reference < stamp:
            raise ValueError("Неверная опора.")
        kind = EXACT_DELTA
        rows = np.arange(32, height - 32, 16)
        offsets = (0, -4, 4, -8, 8, -16, 16, -32, 32)
        if rows.size:
            dy = min(offsets, key=lambda offset:
                     np.count_nonzero(rgb[rows, ::16] != previous[rows-offset, ::16]))
        base = shifted(previous, dy)
        changed = (rgb != base).any(axis=2)
        xs = np.flatnonzero(changed.any(axis=0))
        ys = np.flatnonzero(changed.any(axis=1))
        if not xs.size:
            rw = rh = 0
        else:
            x, y = int(xs[0]), int(ys[0])
            rw, rh = int(xs[-1])-x+1, int(ys[-1])-y+1
            pixels = rgb[y:y+rh, x:x+rw]
    elif reference != ANCHOR:
        raise ValueError("Неверный номер независимой опоры.")
    payload = b""
    if rw:
        def candidate(mode, array):
            raw = array.tobytes()
            portable = zlib.compress(raw, 1)
            # Получатель может пережать данные для панели. Обе формы должны
            # укладываться в бюджет очереди. Небольшие записи дешевле оставить как есть.
            best_mode, best = mode, portable
            if zstd_limit and 96 < len(portable) <= zstd_limit:
                alternate = zstd_pack(raw)
                if alternate is not None and len(alternate)+8 < len(best):
                    best_mode, best = mode | 128, alternate
                if allow_tiles and mode == XOR_DELTA and len(best) > 64:
                    sparse = sparse_payload(array, changed[y:y+rh,x:x+rw])
                    if sparse is not None and len(sparse)+8 < len(best):
                        best_mode, best = TILE_DELTA | 128, sparse
            return best_mode, best
        candidates = [candidate(kind,pixels)]
        if pixels.size >= 256:
            for axis, key_kind in ((1, LEFT_KEY), (0, UP_KEY)):
                predicted = pixels.copy()
                if axis == 1: predicted[:,1:] -= pixels[:,:-1]
                else: predicted[1:] -= pixels[:-1]
                candidates.append(candidate(key_kind + int(kind == EXACT_DELTA),predicted))
            if kind == EXACT_DELTA:
                candidates.append(candidate(XOR_DELTA,pixels ^ base[y:y+rh,x:x+rw]))
        kind, payload = min(candidates, key=lambda pair: len(pair[1]))
    header = MEDIA.pack(MAGIC, kind) + REGION.pack(width, height, reference, dy, x, y, rw, rh)
    return header + payload


def restore(data, stamp, sizes, previous=None, reference=None):
    """Эталон для независимой проверки декодера панели и передачи пиксель в пиксель."""
    import numpy as np
    if len(data) < 4 or (data[3]&127) not in EXACT:
        raise ValueError("Ожидалась точная область.")
    data = panel_record(data, sizes, 1920*1080*3+65536)
    key = inspect_record(data, sizes, lambda _: False)
    w, h, parent, dy, x, y, rw, rh = REGION.unpack_from(data, MEDIA.size)
    if not 0 <= stamp < ANCHOR:
        raise ValueError("Некорректное время.")
    if key:
        rgb = np.zeros((h,w,3), dtype=np.uint8)
    else:
        if reference != parent or not parent < stamp or previous is None or previous.shape != (h,w,3):
            raise ValueError("Нужен опорный кадр.")
        rgb = shifted(previous, dy).copy()
    if rw:
        decoder = zlib.decompressobj()
        expected = rw*rh*3
        buf = decoder.decompress(data[MEDIA.size+REGION.size:], expected+1)
        if len(buf) != expected or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
            raise ValueError("Некорректный объём распакованных пикселей.")
        patch = np.frombuffer(buf,np.uint8).reshape(rh,rw,3)
        if data[3] in (LEFT_KEY, LEFT_DELTA):
            patch = np.add.accumulate(patch,axis=1,dtype=np.uint8)
        elif data[3] in (UP_KEY, UP_DELTA):
            patch = np.add.accumulate(patch,axis=0,dtype=np.uint8)
        elif data[3] == XOR_DELTA:
            patch = patch ^ rgb[y:y+rh,x:x+rw]
        rgb[y:y+rh,x:x+rw] = patch
    return rgb


class ScreenEncoder:
    """Стоимость новой опоры и текущий бюджет решают, когда вернуться к видео."""
    def __init__(self, allow_zstd=False, allow_tiles=False):
        self.allow_zstd = allow_zstd
        self.allow_tiles = allow_zstd and allow_tiles
        self.previous = None
        self.reference = ANCHOR
        self.last_key = -1
        self.next_probe = 0
        self.probe_sample = None
        self.last_account = None
        self.credit = 0.

    def choose(self, rgb, stamp, refresh, rate, fps, limit):
        import numpy as np
        if self.previous is None and stamp < self.next_probe and not refresh:
            return None
        # A bounded byte reserve covers occasional larger changes on an otherwise quiet screen.
        # The network scheduler still gates every record on voice playout and peer feedback.
        burst = min(limit, max(3000, 3 * rate // 16))
        elapsed = 0 if self.last_account is None else max(0, stamp - self.last_account)
        self.credit = burst if self.last_account is None else min(burst, self.credit + elapsed * rate / 8000)
        self.last_account = stamp
        same_size = self.previous is not None and self.previous.shape == rgb.shape
        key = refresh or not same_size or stamp - self.last_key >= 2000
        sample = rgb[::8, ::8]
        if key and rgb.size > 200000:
            residual = sample[:,1:] - sample[:,:-1]
            if len(zlib.compress(residual.tobytes(),1)) > residual.size * .90:
                self.previous, self.reference, self.next_probe = None, ANCHOR, stamp + 1000
                self.probe_sample = None
                return None
        record = exact(rgb, stamp, None if key else self.previous, ANCHOR if key else self.reference,
                       limit - MEDIA.size - REGION.size if self.allow_zstd else 0, self.allow_tiles)
        usual = min(limit, max(3000, rate//16)) if key else min(limit, max(400, rate//(6*fps)))
        if len(record) > usual:
            reference_sample = self.previous[::8, ::8] if same_size else self.probe_sample
            stable = (reference_sample is not None and reference_sample.shape == sample.shape
                      and np.count_nonzero(np.any(sample != reference_sample, axis=2)) <= sample.shape[0]*sample.shape[1]*.08)
            allowed = burst if key else min(burst, max(400, rate//24))
            if not stable or len(record) > min(self.credit, allowed):
                # Keep only a small sample of a near-budget anchor. A photograph or a large
                # change keeps the ordinary video fallback and its slower probe interval.
                probe_soon = key and len(record) <= burst
                self.probe_sample = sample.copy() if probe_soon else None
                self.previous, self.reference = None, ANCHOR
                self.next_probe = stamp + (225 if probe_soon else 1000)
                return None
        self.previous, self.reference = rgb, stamp
        self.probe_sample = None
        self.credit = max(0., self.credit - len(record))
        if key:
            self.last_key = stamp
        return record
