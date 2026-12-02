"""Сравнение представлений одной последовательности точных кадров «Призмы»."""
import json
from pathlib import Path
import runpy
import time

import numpy as np


prism = runpy.run_path(str(Path(__file__).resolve().parents[1] / "browser/tor-browser/linux/air_prism.py"))
sizes = {(640, 360)}


def sequence(count):
    rng = np.random.default_rng(42)
    tile = rng.integers(10, 125, (8, 8, 3), dtype=np.uint8)
    background = np.tile(tile, (45, 80, 1))
    for tick in range(36):
        image = background.copy()
        for index in range(count):
            x = 16 + (index * 127 + tick % 5) % 596
            y = 12 + index * 97 % 320
            image[y:y+7, x:x+9] = ((tick*7 + index*19) % 256, 200, 140)
        yield image


def measure(frames, enabled):
    total = deltas = tiles = 0
    elapsed = 0.0
    previous = None
    for tick, image in enumerate(frames):
        independent = tick % 20 == 0
        start = time.perf_counter()
        args = {} if independent else dict(previous=previous, reference=tick-1)
        record = prism["exact"](image, tick, zstd_limit=96*1024-22, allow_tiles=enabled, **args)
        elapsed += time.perf_counter() - start
        previous = prism["restore"](record, tick, sizes, previous, tick-1)
        if not np.array_equal(previous, image):
            raise AssertionError("Ошибка реконструкции RGB")
        total += len(record)
        if not independent:
            deltas += len(record)
        tiles += record[3] == (128 | prism["TILE_DELTA"])
    return dict(bytes=total, deltaBytes=deltas, tileRecords=tiles, encodeMsPerFrame=round(elapsed*1000/len(frames), 2))


if __name__ == "__main__":
    if not prism["_zstd"]():
        raise SystemExit("Требуется libzstd")
    output = {}
    for count in (1, 2, 6, 12):
        frames = list(sequence(count))
        output[str(count)] = dict(previous=measure(frames, False), negotiated=measure(frames, True))
    print(json.dumps(output, indent=2))
