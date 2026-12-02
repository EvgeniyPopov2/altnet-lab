#!/bin/sh
# Creates a lab-only V4L2 camera and stays attached to its owner through stdin.
set -eu
case "$1" in red|blue) color=$1;; *) exit 2;; esac
case "${2:-360p30}" in
    360p30) size=640x360; fps=30; frames=90 ;;
    720p30) size=1280x720; fps=30; frames=60 ;;
    720p60) size=1280x720; fps=60; frames=60 ;;
    *) exit 2 ;;
esac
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
/usr/bin/ffmpeg -nostdin -loglevel error -re -f lavfi -i "testsrc2=size=$size:rate=$fps,trim=end_frame=$frames,loop=loop=-1:size=$frames:start=0,setpts=N/($fps*TB),drawbox=x=0:y=0:w=140:h=140:color=$color:t=fill" -c:v rawvideo -threads 1 -pix_fmt yuv420p -f v4l2 /dev/video43 &
producer=$!
sleep 1
kill -0 "$producer"
echo ready
cat >/dev/null
