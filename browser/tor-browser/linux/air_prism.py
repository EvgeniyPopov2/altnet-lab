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
KEYS = (EXACT_KEY, LEFT_KEY, UP_KEY)
EXACT = (*KEYS, EXACT_DELTA, LEFT_DELTA, UP_DELTA, XOR_DELTA)


def inspect_record(data, sizes, vp8_key):
    if len(data) <= MEDIA.size:
        raise ValueError("Короткая запись Призмы.")
    magic, kind = MEDIA.unpack_from(data)
    if magic != MAGIC or kind not in (*EXACT, MOTION_KEY, MOTION_DELTA):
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
            or has_pixels != bool(rw) or (not rw and (x or y))):
        raise ValueError("Область за пределами экрана.")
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


def exact(rgb, stamp, previous=None, reference=ANCHOR):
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
        def compressed(array):
            return zlib.compress(array.tobytes(), 1)
        payload = compressed(pixels)
        if pixels.size >= 256:
            # Пропускаем три полных прохода по несжимаемому шуму при живом захвате
            # через отдельную оценку бюджета в ScreenEncoder.
            candidates = [(kind, payload)]
            for axis, key_kind in ((1, LEFT_KEY), (0, UP_KEY)):
                predicted = pixels.copy()
                if axis == 1: predicted[:,1:] -= pixels[:,:-1]
                else: predicted[1:] -= pixels[:-1]
                candidates.append((key_kind + int(kind == EXACT_DELTA), compressed(predicted)))
            if kind == EXACT_DELTA:
                candidates.append((XOR_DELTA, compressed(pixels ^ base[y:y+rh,x:x+rw])))
            kind, payload = min(candidates, key=lambda pair: len(pair[1]))
    header = MEDIA.pack(MAGIC, kind) + REGION.pack(width, height, reference, dy, x, y, rw, rh)
    return header + payload


def restore(data, stamp, sizes, previous=None, reference=None):
    """Эталон для независимой проверки декодера панели и передачи пиксель в пиксель."""
    import numpy as np
    if len(data) < 4 or data[3] not in EXACT:
        raise ValueError("Ожидалась точная область.")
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
    def __init__(self):
        self.previous = None
        self.reference = ANCHOR
        self.last_key = -1
        self.next_probe = 0

    def choose(self, rgb, stamp, refresh, rate, fps, limit):
        if self.previous is None and stamp < self.next_probe and not refresh:
            return None
        same_size = self.previous is not None and self.previous.shape == rgb.shape
        key = refresh or not same_size or stamp - self.last_key >= 2000
        # Дешёвая проба экономит время CPU при первой картинке с фотографическим шумом.
        if key and rgb.size > 200000:
            sample = rgb[::12,::12]
            residual = sample[:,1:] - sample[:,:-1]
            if len(zlib.compress(residual.tobytes(),1)) > residual.size * .90:
                self.previous, self.reference, self.next_probe = None, ANCHOR, stamp + 1000
                return None
        record = exact(rgb, stamp, None if key else self.previous, ANCHOR if key else self.reference)
        # Первое изображение можно накопить, устойчивый поток укладывается в бюджет кадра.
        allowance = min(limit, max(3000, rate//16)) if key else min(limit, max(400, rate//(6*fps)))
        if len(record) > allowance:
            self.previous = None
            self.reference = ANCHOR
            self.next_probe = stamp + 1000
            return None
        self.previous, self.reference = rgb, stamp
        if key:
            self.last_key = stamp
        return record
