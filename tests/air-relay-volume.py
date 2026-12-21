"""Сравнение объёма исходящих медиапакетов. Управление и TLS в расчёт не входят."""
from pathlib import Path
import json
import runpy
import time

fixtures = runpy.run_path(str(Path(__file__).with_name("air-relay-scale.py")))


def measure(count):
    tree = fixtures["network"]()
    member, uid = fixtures["member"], fixtures["uid"]
    tree.members = {uid(i):member(4 if i <= 80 else 0) for i in range(1, count+1)}
    tree.refresh()
    assert len(tree.routes) == count and tree.demand == {0}
    size = packets = 0
    elapsed = 0.
    video, sound = bytes(7500), bytes(60)
    # Одна секунда при 30 кадрах/с и 50 звуковых блоках/с без ожидания сети.
    for i in range(150):
        if i % 30 == 0:
            start = time.perf_counter()
            tree.refresh()
            elapsed += (time.perf_counter()-start)*1000
        if i % 5 == 0:
            tree.publish(0, i, i == 0, video)
        if i % 3 == 0:
            tree.publish(5, 0, False, sound)
        for output in tree.outputs.values():
            if i % 5 == 0:
                data = output.frames.popleft()
                output.size -= len(data)
                packets += 1
                size += len(data)
            if i % 3 == 0:
                packets += 1
                size += len(output.audio.get_nowait())
    assert sum(tree.source.numbers) == 80 and packets == 320 and len(tree.outputs) == 4
    return dict(viewers=count, rootMediaNeighbors=len(tree.outputs), signedPackets=80,
                rootTransmissions=packets, rootMediaBytes=size, meanPlanMs=round(elapsed/5,3))


if __name__ == "__main__":
    assert __debug__
    runs = [measure(count) for count in (4,64,256)]
    assert len({r["rootMediaBytes"] for r in runs}) == 1
    print(json.dumps(dict(
        scope="One quality in memory, 30 x 7500-byte synthetic video and 50 x 60-byte sound frames. "
              "Includes media signatures and encryption. Excludes TLS, control, overlay and capture.",
        runs=runs), indent=2))
