"""Run on Ubuntu with the installed client. No network, no user media or account."""
import json
from pathlib import Path
import subprocess
import sys

worker = Path("/opt/altnet-browser/Browser/altnet-linux/document_cdr.py")


def encode(*options):
    result = subprocess.check_output(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=445:duration=2",
         "-metadata", "title=private-fixture", "-threads", "1", *options, "pipe:1"], timeout=20)
    if options[-1] == "wav":
        # A non-seekable FFmpeg pipe leaves invalid RIFF and data lengths.
        import struct
        result = bytearray(result)
        start = result.index(b"data")
        struct.pack_into("<I", result, 4, len(result) - 8)
        struct.pack_into("<I", result, start + 4, len(result) - start - 8)
    return result


def verify(kind, sample, accept):
    p = subprocess.run(["/usr/bin/python3", "-IB", str(worker), kind], input=sample,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=235)
    if not accept:
        assert p.returncode == 10 and not p.stdout, (kind, p.returncode)
        return
    assert p.returncode == 0 and p.stdout.startswith(b"OggS") and b"private-fixture" not in p.stdout
    streams = json.loads(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_streams", "-of", "json", "pipe:0"], input=p.stdout, timeout=10))["streams"]
    assert len(streams) == 1 and streams[0]["codec_name"] == "opus" and streams[0]["channels"] == 1


def exercise(group):
    cases = {
        "a": [("wav", ["-c:a", "pcm_s16le", "-ac", "2", "-f", "wav"]),
              ("flac", ["-c:a", "flac", "-f", "flac"])],
        "b": [("webm", ["-c:a", "libopus", "-f", "webm"]),
              ("ogg", ["-c:a", "libvorbis", "-f", "ogg"])],
        "c": [("mp3", ["-c:a", "libmp3lame", "-f", "mp3"])]
    }
    for fmt, options in cases[group]:
        verify("music-source", encode(*options), True)
        print(fmt, "ok", flush=True)
    if group == "a":
        verify("music-source", b"#EXTM3U\ninvalid\n", False)
        print("playlist rejected")
    if group == "b":
        verify("music-source", encode("-map", "0:a", "-map", "0:a", "-c:a", "libopus", "-f", "webm"), False)
        print("extra stream rejected")
    if group == "c":
        verify("music-cut", bytes(48000 * 60 + 2), False)
        print("oversized selection rejected")


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 2 or sys.argv[1] not in ("a", "b", "c"):
        raise SystemExit("Use a, b or c")
    exercise(sys.argv[1])
