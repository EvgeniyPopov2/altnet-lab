#!/bin/sh
# Creates a lab-only V4L2 camera and stays attached to its owner through stdin.
set -eu
case "$1" in red|blue) color=$1;; *) exit 2;; esac
test ! -e /dev/video43
test ! -e /sys/module/v4l2loopback
sudo -n modprobe v4l2loopback devices=1 video_nr=43 card_label=AltNetAcceptance exclusive_caps=1
producer=
cleanup() {
    if [ -n "$producer" ]; then kill "$producer" 2>/dev/null || true; wait "$producer" 2>/dev/null || true; fi
    sudo -n modprobe -r v4l2loopback
}
trap cleanup EXIT
udevadm settle
test "$(cat /sys/class/video4linux/video43/name)" = AltNetAcceptance
sudo -n setfacl -m "u:$(id -un):rw" /dev/video43
/usr/bin/ffmpeg -nostdin -loglevel error -re -f lavfi -i "testsrc2=size=1920x1080:rate=60,drawbox=x=0:y=0:w=140:h=140:color=$color:t=fill" -c:v rawvideo -threads 1 -pix_fmt yuv420p -f v4l2 /dev/video43 &
producer=$!
# FFmpeg may still be opening the device while its process is already alive.
attempt=0
while ! grep -q '^YU12:1920x1080@' /sys/class/video4linux/video43/format; do
    kill -0 "$producer"
    attempt=$((attempt + 1))
    [ "$attempt" -lt 100 ] || exit 1
    sleep .1
done
v4l2-ctl -d /dev/video43 --set-parm=60 >/dev/null
python3 - <<'PY'
from fractions import Fraction
from pathlib import Path
geometry, rate = Path("/sys/class/video4linux/video43/format").read_text().strip().split("@")
assert geometry == "YU12:1920x1080" and Fraction(rate) == 60
PY
echo ready
cat >/dev/null
