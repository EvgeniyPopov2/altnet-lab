"""Compare low-delay camera encoders on the same recorded 4:2:0 samples.

Pass the Foreman CIF Y4M file from Xiph or its first 120 frames on standard input.
No network, microphone or camera is used by this comparison.
"""
import hashlib
import json
import math
import subprocess
import sys
import time

import numpy as np


W, H, N = 352, 288, 120
RATE = 30000 / 1001
FRAME_BYTES = W * H * 3 // 2


def take_frames(file):
    header = file.readline(512).split()
    if not {b"YUV4MPEG2", b"W352", b"H288", b"F30000:1001"}.issubset(header):
        raise ValueError("Expected Foreman CIF Y4M at 30000/1001 fps")
    frames = []
    for _ in range(N):
        if file.readline(512).strip() != b"FRAME":
            raise ValueError("Missing picture")
        frame = file.read(FRAME_BYTES)
        if len(frame) != FRAME_BYTES:
            raise ValueError("Short picture")
        frames.append(frame)
    return b"".join(frames)


def ff(args, payload):
    return subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", *args],
                          input=payload, stdout=subprocess.PIPE, check=True).stdout


def compare(raw):
    configs = {
        "VP8": ["-c:v", "libvpx", "-deadline", "realtime", "-cpu-used", "8"],
        "VP9": ["-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8", "-row-mt", "1"],
        "AV1": ["-c:v", "libaom-av1", "-usage", "realtime", "-cpu-used", "8", "-row-mt", "1"],
    }
    fmt = ["-f", "rawvideo", "-pixel_format", "yuv420p", "-video_size", f"{W}x{H}",
           "-framerate", "30000/1001", "-i", "pipe:0"]
    luma = np.frombuffer(raw, np.uint8).reshape(N, FRAME_BYTES)[:, :W*H]
    rows = []
    for target in (95, 220):
        for codec, flags in configs.items():
            rate = f"{target}k"
            args = [*fmt, *flags, "-threads", "2", "-lag-in-frames", "0", "-g", "60",
                    "-b:v", rate, "-minrate", rate, "-maxrate", rate, "-bufsize", rate, "-f", "ivf", "pipe:1"]
            start = time.monotonic()
            coded = ff(args, raw)
            elapsed = time.monotonic() - start
            decoded = ff(["-threads", "2", "-i", "pipe:0", "-pix_fmt", "yuv420p",
                          "-threads", "1", "-f", "rawvideo", "pipe:1"], coded)
            if len(decoded) != len(raw):
                raise ValueError("Changed frame count or geometry")
            other = np.frombuffer(decoded, np.uint8).reshape(N, FRAME_BYTES)[:, :W*H]
            error = np.mean(np.square(luma.astype(np.float32) - other))
            rows.append(dict(codec=codec, targetKbps=target, actualKbps=round(8*len(coded)*RATE/N/1000, 1),
                             encoderFps=round(N/elapsed, 1), lumaPsnrDb=round(10*math.log10(255**2/error), 2)))
    return rows


if __name__ == "__main__":
    raw = take_frames(sys.stdin.buffer)
    if hashlib.sha256(raw).hexdigest() != "c9d1817ae6092b4e7607e007b725b4683194f64209e2a1c2237c2d2f31b3d62f":
        raise ValueError("Unexpected Foreman sample checksum")
    print(json.dumps({"inputSha256": hashlib.sha256(raw).hexdigest(),
                      "frames": N, "results": compare(raw)}))
