#!/usr/bin/env python3
"""Rebuild the native browser icon bundle from AltNet's selected logo (Pillow required)."""
from xml.etree import ElementTree
from io import BytesIO
from pathlib import Path
import tarfile
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
# Вектор мастер-знака использует только цветные грани на сетке 64 × 64.
master = (ROOT / "design/altnet-plane.svg").read_bytes()
scale = 32
image = Image.new("RGBA", (64 * scale, 64 * scale))
draw = ImageDraw.Draw(image)
for shape in ElementTree.fromstring(master).findall("{http://www.w3.org/2000/svg}polygon"):
    points = [tuple(round(float(n) * scale) for n in pair.split(",")) for pair in shape.attrib["points"].split()]
    draw.polygon(points, fill=shape.attrib["fill"])
files = {}


def png(size):
    output = BytesIO()
    image.resize((size, size), Image.Resampling.LANCZOS).save(output, format="PNG", optimize=False, compress_level=9)
    return output.getvalue()


for size in (16, 22, 24, 32, 48, 64, 128, 256):
    files[f"default{size}.png"] = png(size)
for size in (70, 150):
    files[f"VisualElements_{size}.png"] = png(size)
files["content/about-logo.png"] = png(256)
files["content/about-logo@2x.png"] = png(512)
files["content/about-logo.svg"] = master
files["content/about-logo-small.svg"] = master
files["content/about-wordmark.svg"] = b'<svg xmlns="http://www.w3.org/2000/svg" width="260" height="64" viewBox="0 0 260 64"><style>text{fill:#294743}@media(prefers-color-scheme:dark){text{fill:#d5eab6}}</style><text x="2" y="49" font-family="sans-serif" font-size="52" font-weight="700">AltNet</text></svg>\n'
(ROOT / "ui/altnet-ui/public/altnet-logo.png").write_bytes(png(256))
ico = BytesIO()
image.save(ico, format="ICO", sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
files["firefox.ico"] = ico.getvalue()
output = ROOT / "browser/tor-browser/assets/altnet-icons.tar"
output.parent.mkdir(parents=True, exist_ok=True)
with tarfile.open(output, "w", format=tarfile.USTAR_FORMAT) as archive:
    for name, data in sorted(files.items()):
        info = tarfile.TarInfo(name)
        info.size = len(data)
        info.mode = 0o644
        info.mtime = 0
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        archive.addfile(info, BytesIO(data))
print(f"Created {output} ({len(files)} assets)")
