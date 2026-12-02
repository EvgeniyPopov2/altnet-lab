"""Сравнение представлений одной последовательности точных кадров «Призмы»."""
import argparse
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


def measure(frames, encoder, **options):
    records = []
    total = deltas = tiles = 0
    elapsed = 0.0
    previous = None
    for tick, image in enumerate(frames):
        independent = tick % 20 == 0
        start = time.perf_counter()
        args = {} if independent else dict(previous=previous, reference=tick-1)
        record = encoder(image, tick, zstd_limit=96*1024-22, **options, **args)
        elapsed += time.perf_counter() - start
        previous = prism["restore"](record, tick, sizes, previous, tick-1)
        if not np.array_equal(previous, image):
            raise AssertionError("Ошибка реконструкции RGB")
        records.append(record)
        total += len(record)
        if not independent:
            deltas += len(record)
        tiles += record[3] == (128 | prism["TILE_DELTA"])
    return dict(bytes=total, deltaBytes=deltas, tileRecords=tiles, encodeMsPerFrame=round(elapsed*1000/len(frames), 2)), records


if __name__ == "__main__":
    if not prism["_zstd"]():
        raise SystemExit("Требуется libzstd")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, help="Локальный air_prism.py предыдущей сборки")
    args = parser.parse_args()
    baseline = runpy.run_path(str(args.baseline))["exact"] if args.baseline else prism["exact"]
    images = runpy.run_path(str(Path(__file__).with_name("bench-air-screen-compression.py")))["images"]
    cases = {f"panel{n}": sequence(n) for n in (1, 2, 6, 12)}
    cases.update({name: images(name) for name in ("editor", "scroll", "motion")})
    output = {}
    for name, stream in cases.items():
        frames = list(stream)
        old, old_records = measure(frames, baseline)
        updated, records = measure(frames, prism["exact"], allow_tiles=True)
        if any(len(new) > len(previous) for new, previous in zip(records, old_records)):
            raise AssertionError(f"{name}: вырос размер записи")
        if args.baseline:
            _, compatible = measure(frames, prism["exact"])
            if compatible != old_records:
                raise AssertionError(f"{name}: изменился поток для старого клиента")
        output[name] = dict(frames=len(frames), previous=old, negotiated=updated)
    print(json.dumps(output, indent=2))
