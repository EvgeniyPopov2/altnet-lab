"""Сборка RNNoise 0.2 для Linux x86-64 из официального архива Xiph."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

SOURCE = "https://github.com/xiph/rnnoise/releases/download/v0.2/rnnoise-0.2.tar.gz"
SHA256 = "90fce4b00b9ff24c08dbfe31b82ffd43bae383d85c5535676d28b0a2b11c0d37"
UNITS = "denoise rnn pitch kiss_fft celt_lpc nnet nnet_default parse_lpcnet_weights rnnoise_data rnnoise_tables".split()

def build(archive, target, compiler):
    if hashlib.sha256(archive.read_bytes()).hexdigest() != SHA256:
        raise ValueError("Ожидался проверенный исходный архив " + SOURCE)
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temp:
        with tarfile.open(archive) as source:
            source.extractall(temp, filter="data")
        root = Path(temp) / "rnnoise-0.2"
        binary = root / "librnnoise.so"
        subprocess.run([*compiler, "-O3", "-shared", "-fPIC", "-fvisibility=hidden",
                        "-DRNNOISE_BUILD", "-Iinclude", "-Isrc", "-o", str(binary),
                        *["src/" + u + ".c" for u in UNITS],
                        str(Path(__file__).resolve().parents[1] / "browser/tor-browser/linux/rnnoise/air_noise.c"), "-lm"], cwd=root, check=True)
        if binary.read_bytes()[:6] != b"\x7fELF\x02\x01":
            raise ValueError("Ожидалась библиотека ELF64")
        shutil.copyfile(binary, target / binary.name)
        shutil.copyfile(root / "COPYING", target / "COPYING")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("compiler", nargs="+", help="cc из Ubuntu 22.04 или кросс-компилятор для x86_64-linux-gnu")
    args = parser.parse_args()
    build(args.archive, args.target, args.compiler)
