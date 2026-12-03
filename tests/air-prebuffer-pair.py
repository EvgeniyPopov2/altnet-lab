"""Replay interrupted, paced recorded speech into two otherwise identical native players."""
import ctypes
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import time
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
SUBJECT = HERE.parent / "browser/tor-browser/linux/air_playout.py"
RECOVERY = runpy.run_path(str(HERE / "air-native-recovery.py"))
ROOM = runpy.run_path(str(HERE / "ubuntu-voice-room.py"))
RATE = 48000
FRAME = 1920


def save(path, value):
    with path.open("x", encoding="utf-8") as file:
        json.dump(value, file, allow_nan=False)


def player(directory, candidate):
    module = RECOVERY["load_subject"](SUBJECT)
    original_library = module.library
    requested = module.attributes
    notifications = []
    events = []
    writes = bytearray()

    def attributes(ms, *, refill=False):
        # The control uses the previous automatic refill. The candidate uses
        # the product implementation directly, including its initial setup.
        return requested(ms, refill=refill and candidate)

    class ObservedLibrary:
        def __init__(self):
            self.lib = original_library()

        def __getattr__(self, name):
            return getattr(self.lib, name)

        def pa_stream_set_underflow_callback(self, stream, callback, user):
            def event(kind, stream):
                attr = self.lib.pa_stream_get_buffer_attr(stream)
                events.append([time.monotonic_ns(), kind, attr.contents.tlength if attr else -1,
                               attr.contents.prebuf if attr else -1])

            @module.Notify
            def underflow(stream, userdata):
                event("underflow", stream)
                callback(stream, userdata)

            @module.Notify
            def started(stream, userdata):
                event("started", stream)

            notifications.extend((underflow, started))
            self.lib.pa_stream_set_started_callback.restype = None
            self.lib.pa_stream_set_started_callback.argtypes = [ctypes.c_void_p, module.Notify, ctypes.c_void_p]
            self.lib.pa_stream_set_started_callback(stream, started, None)
            return self.lib.pa_stream_set_underflow_callback(stream, underflow, user)

        def pa_stream_write(self, stream, data, count, *rest):
            code = self.lib.pa_stream_write(stream, data, count, *rest)
            if code == 0:
                writes.extend(ctypes.string_at(data, count))
            return code

    def report(index, target, actual):
        events.append([time.monotonic_ns(), "target", target, actual])
        if len([v for v in events if v[1] == "target"]) == 1:
            print("ready", flush=True)

    with patch.object(module, "attributes", attributes), patch.object(module, "library", ObservedLibrary), patch.object(module, "report", report):
        module.play("speakers")
    (directory / "written.pcm").write_bytes(writes)
    save(directory / "player.json", events)


def run_case(directory, candidate, scenario):
    import numpy as np
    directory.mkdir(mode=0o700)
    pcm, word, positions = RECOVERY["speech_source"](Path("/usr/share/sounds/alsa/Front_Center.wav"), 18)
    # First outage activates the ordinary adaptive LONG setting. Real PCM resumes
    # at its original 20 ms cadence. A separate profile includes a second stall.
    stops = [(3.,1.1),(8.,2.6),(12.,1.3)]
    if scenario == "repeated-stall":
        stops += [(8.46,.36),(12.48,.36)]
    def target(i):
        s = i / 50
        return s + sum(gap for at,gap in stops if s >= at)

    with ExitStack() as stack:
        stack.enter_context(ROOM["sound"](directory))
        capture = stack.enter_context((directory / "monitor.pcm").open("xb"))
        log = stack.enter_context((directory / "private.log").open("xb"))
        monitor = ROOM["child"](stack, ["parec","--device=speakers.monitor","--raw","--rate=48000",
            "--channels=1","--format=s16le","--latency-msec=20"], stdout=capture,stderr=log)
        child = ROOM["child"](stack, [sys.executable,"-IB",__file__,"player",str(directory),str(int(candidate))],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=log,bufsize=0)
        assert child.stdout.readline().strip() == b"ready"
        until = time.monotonic() + 8
        while capture.tell() < RATE // 2:
            assert time.monotonic() < until and monitor.poll() is None
            time.sleep(.02)
        first_sample = capture.tell() // 2
        start = time.monotonic()
        arrivals = []
        for i in range(len(pcm)//FRAME):
            time.sleep(max(0., start + target(i) - time.monotonic()))
            arrivals.append(time.monotonic()-start)
            block = b"\x01" + pcm[i*FRAME:(i+1)*FRAME]
            sent = 0
            while sent < len(block):
                sent += os.write(child.stdin.fileno(), block[sent:])
        # Keep the monitored sink active long enough to hear its tail.
        time.sleep(1.)
        child.stdin.close()
        assert child.wait(timeout=6) == 0
        monitor.terminate()
        monitor.wait(timeout=3)
    events = json.loads((directory / "player.json").read_bytes())
    written = (directory / "written.pcm").read_bytes()
    full_word = word.astype("<i2").tobytes()
    end = exact = 0
    for _ in positions:
        at = written.find(full_word, end)
        if at < 0:
            break
        exact += 1
        end = at + len(full_word)
    heard = RECOVERY["speech_checks"](np.fromfile(directory/"monitor.pcm", "<i2").astype(float),
        word, [arrivals[pos*50] for pos in positions], first_sample)
    pairs = []
    last_stop = None
    for stamp, kind, tlength, prebuf in events:
        elapsed = stamp/1e9-start
        if kind == "underflow" and elapsed > .8:
            last_stop = elapsed
        elif kind == "started" and last_stop is not None:
            pairs.append({"stop":last_stop,"resume":elapsed,"ms":round(1000*(elapsed-last_stop),1),
                         "effectiveTargetMs":tlength/96,"effectivePrebufferMs":prebuf/96})
            last_stop = None
    result = dict(policy="cap-long-restart" if candidate else "unchanged", profile=scenario,
        subjectSha256=hashlib.sha256(SUBJECT.read_bytes()).hexdigest(),
        exactWritten=exact, expectedSpoken=len(positions), speech=heard, underflows=pairs,
        heardLagMs=[round(1000*(r["heardSeconds"]-r["sourceSeconds"]),1) for r in heard if r["whole"]],
        maximumDeliveryLatenessMs=max(1000*(t-target(i)) for i,t in enumerate(arrivals)),
        targetTransitionsMs=[e[2] for e in events if e[1]=="target"])
    result["measurementValid"] = (exact == len(positions) and all(r["whole"] for r in heard)
        and len(heard) == len(positions) and len(pairs) >= 3 and result["maximumDeliveryLatenessMs"] < 100
        and 700 in result["targetTransitionsMs"])
    return result


if __name__ == "__main__":
    if sys.argv[1] == "player":
        player(Path(sys.argv[2]), bool(int(sys.argv[3])))
    else:
        directory, scenario = Path(sys.argv[1]), sys.argv[2]
        assert scenario in ("paced", "repeated-stall")
        directory.mkdir(mode=0o700)
        order = (False, True) if scenario == "paced" else (True, False)
        result = [run_case(directory / str(int(use)), use, scenario) for use in order]
        save(directory / "comparison.json", result)
        print([(r["policy"],r["measurementValid"],len(r["underflows"]),r["heardLagMs"]) for r in result])

        assert all(r["measurementValid"] for r in result), "Incomplete speech or native comparison"
        baseline = next(r for r in result if r["policy"] == "unchanged")
        current = next(r for r in result if r["policy"] == "cap-long-restart")
        assert len(current["underflows"]) <= len(baseline["underflows"]), "Additional playback interruptions"
        assert any(p["effectivePrebufferMs"] > 420 for p in baseline["underflows"])
        assert all(0 < p["effectivePrebufferMs"] <= 420 for p in current["underflows"])
