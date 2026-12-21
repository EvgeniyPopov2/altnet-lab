"""Isolated test of the installed Ubuntu screen path and encoder fallback.
The parent always creates a private Xvfb display before approving capture.
"""
import os
import subprocess
import sys

probe = r"""
import sys,time,os,asyncio,json,base64,av
from unittest.mock import patch
from types import SimpleNamespace
sys.path.insert(0,"/opt/altnet-browser/Browser/altnet-linux")
import air_live as live,air_capture as capture,air_tracks
assert os.environ["DISPLAY"].startswith(":") and os.environ.get("XAUTHORITY")
async def main():
    async def approve(args):
        assert args[0]=="/usr/bin/zenity"
        return b"desktop"
    lobby=SimpleNamespace(pending={},known={"stub":({"device":"test"},None)},route_current=lambda: True)
    client=live.Live(lobby,vars(air_tracks),vars(capture),{},None)
    args=dict(live="c123456789012345:123",source="screen",format="720p30",
              action="host",allow=[dict(id="stub",device="test",epoch=1)],accelerate=True)
    stats={}
    from ctypes import CDLL,c_char_p,c_ulong,c_void_p,c_int
    x=CDLL('libX11.so.6')
    x.XOpenDisplay.restype=c_void_p
    d=c_void_p(x.XOpenDisplay(None))
    assert d
    root=c_ulong(x.XDefaultRootWindow(d))
    x.XDefaultGC.restype=c_void_p
    gc=c_void_p(x.XDefaultGC(d,0))
    assert root and gc
    try:
        with patch.object(capture,"selection",approve):
            await client.command('airTrackOpen',args)
            dec=av.CodecContext.create("vp8","r")
            counts=0
            samples=set()
            started=time.monotonic()
            while time.monotonic()-started<5:
                x.XSetForeground(d,gc,c_ulong(0x55aa99 if int((time.monotonic()-started)*4)%2 else 0x156899))
                x.XFillRectangle(d,root,gc,0,0,640,360)
                x.XFlush(d)
                result=await client.command('airTrackPoll',args)
                assert not result['mic']
                for entry in result["frames"]:
                    for frame in dec.decode(av.Packet(base64.b64decode(entry['data']))):
                        samples.add(memoryview(frame.planes[0])[100])
                        counts+=1
                await asyncio.sleep(.018)
            assert counts>80 and len(samples)>=2
            stats["screen"]={"frames":counts,"seconds":5,"changing":True,"gpu":result["gpu"]}
    finally:
        await client.command("airTrackStop",args)
        await asyncio.sleep(.25)
        x.XCloseDisplay(d)
    f=av.VideoFrame(640,360,"yuv420p")
    for p in f.planes:p.update(bytes([128])*p.buffer_size)
    f.time_base=live.Fraction(1,30)
    f.pts=1
    layer=live.Layer(f,live.modes((1280,720,30))[0],["/dev/dri/renderD9999"])
    data=layer.encode(f,33)
    assert air_tracks.keyframe(data,"720p30") and not layer.hardware and not layer.gpu
    layer.close()
    stats["unavailableDeviceFallback"]="decoded-keyframe" if av.CodecContext.create("vp8","r").decode(av.Packet(data)) else "failed"
    assert stats["unavailableDeviceFallback"]=="decoded-keyframe"
    print(json.dumps(stats))
asyncio.run(main())
"""

if __name__ == "__main__":
    env = dict(os.environ, TMPDIR="/dev/shm", XDG_SESSION_TYPE="x11")
    env.pop("DISPLAY", None)
    env.pop("XAUTHORITY", None)
    subprocess.run(["/usr/bin/xvfb-run", "-a", "-s", "-screen 0 1280x720x24 -nolisten tcp",
                    sys.executable, "-IB", "-c", probe], check=True, env=env, timeout=40)
