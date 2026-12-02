"""Usage: python3 tests/bench-prism-lossless-audio.py /path/to/srla

Compare 20 ms source blocks on the same mono 48 kHz, 16-bit Russian utterance.
"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import wave


def run(args, data=None):
    return subprocess.run(args, input=data, capture_output=True, check=True).stdout


def compare(executable, directory):
    phrase = "Один участник проверяет звук, другой показывает экран. Повторяем тихую и громкую речь."
    speech = run(["espeak-ng", "--stdout", "-v", "ru", phrase])
    source = directory / "input.wav"
    ffmpeg = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    run([*ffmpeg, "-i", "pipe:0", "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(source)], speech)
    with wave.open(str(source), "rb") as wav:
        frames = wav.getnframes()
        pcm = wav.readframes(frames)
    results = []
    for mode in ("FLAC", "SRLA-0", "SRLA-4"):
        packed = directory / ("audio.flac" if mode == "FLAC" else "audio.srl")
        if mode == "FLAC":
            encode = [*ffmpeg, "-i", str(source), "-c:a", "flac", "-compression_level", "5", "-frame_size", "960", str(packed)]
            decode = [*ffmpeg, "-i", str(packed), "-f", "s16le", "pipe:1"]
        else:
            encode = [executable, "-e", "-m", mode[-1], "-B", "960", "-V", "0", "-L", "1", str(source), str(packed)]
            output = directory / "decoded.wav"
            decode = [executable, "-d", str(packed), str(output)]
        begin = time.monotonic()
        run(encode)
        encode_seconds = time.monotonic() - begin
        restored = run(decode)
        if mode != "FLAC":
            with wave.open(str(output), "rb") as wav:
                if (wav.getframerate(), wav.getsampwidth(), wav.getnchannels()) != (48000, 2, 1):
                    raise ValueError("Changed audio format")
                restored = wav.readframes(wav.getnframes())
        if pcm != restored:
            raise ValueError("Decoded samples differ")
        results.append({"name": mode, "kbps": round(packed.stat().st_size*8*48000/frames/1000, 1),
                        "encodeSeconds": round(encode_seconds, 4), "exact": True})
    return {"samples": frames, "results": results}


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        print(json.dumps(compare(sys.argv[1], Path(work))))
