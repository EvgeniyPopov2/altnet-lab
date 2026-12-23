"""Opt-in live interoperability test. Use an isolated Windows QA profile and a trusted lab publisher only."""
import argparse
import os
from pathlib import Path
import re
import struct
import subprocess
import threading


def exercise(peer_file, cid, expected):
    if os.name != "nt" or not re.fullmatch("b[a-z2-7]{58}", cid):
        raise ValueError("Expected Windows and canonical test CID")
    root = Path(os.environ["LOCALAPPDATA"]) / "AltNet/Desktop"
    if not (root / "accepted").is_file() or not (root / "data/fast-node.dpapi").is_file():
        raise ValueError("Use an existing, paired test profile")
    peer = peer_file.read_text(encoding="ascii").strip()
    if not re.fullmatch(r"tls://[a-f0-9.\[\]:]+:[0-9]{1,5}[?]key=[0-9a-f]{64}", peer):
        raise ValueError("Expected one pinned TLS peer")
    if not 0 < expected.stat().st_size <= 72 * 1024 * 1024:
        raise ValueError("Expected a bounded CAR fixture")
    command = [root / "app/AltNet.exe", "fast-session"]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as child:
        timer = threading.Timer(145, child.kill)
        timer.start()
        try:
            def request(line):
                child.stdin.write((line + "\n").encode("ascii"))
                child.stdin.flush()
                frame = child.stdout.read(4)
                if len(frame) != 4:
                    raise RuntimeError("Connection failed")
                return struct.unpack(">I", frame)[0]

            if request("fast " + peer) != 1 or request("ping") != 1:
                raise RuntimeError("No authenticated reply")
            length = request(cid)
            if length != expected.stat().st_size or child.stdout.read(length) != expected.read_bytes():
                raise RuntimeError("CAR mismatch")
            child.stdin.close()
            if child.wait(10):
                raise RuntimeError("Unexpected session exit")
            print("Authenticated round trip and CAR verified", length)
        finally:
            timer.cancel()
            if child.poll() is None:
                child.kill()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--peer-file", required=True, type=Path)
    parser.add_argument("--cid", required=True)
    parser.add_argument("--expected", required=True, type=Path)
    exercise(**vars(parser.parse_args()))
