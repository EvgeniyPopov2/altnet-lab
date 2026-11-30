"""Run under xvfb-run. Capture only the disposable test display, using production FFmpeg/IVF."""
import asyncio
import os
from pathlib import Path
import runpy
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"browser/tor-browser/linux"))
import air_capture
from air_tracks import FORMATS, MAX_FRAME, keyframe


class NativeCapture(unittest.IsolatedAsyncioTestCase):
    async def test_source_picker(self):
        with patch.dict(os.environ, {"DISPLAY":"localhost:10","XDG_SESSION_TYPE":"x11"}):
            self.assertIsNone(air_capture.display_name())
        with patch.dict(os.environ, {"DISPLAY":":17","XDG_SESSION_TYPE":"wayland"}):
            self.assertIsNone(air_capture.display_name())
        with patch.object(air_capture,"capabilities",return_value={"screen":True}):
            async def denied(args):
                raise ValueError("cancelled")
            with patch.object(air_capture,"selection",denied):
                with self.assertRaisesRegex(ValueError,"cancelled"): await air_capture.screen_input(30)

    async def test_x11(self):
        self.assertTrue(air_capture.display_name(),"Run with xvfb-run and XDG_SESSION_TYPE=x11")
        for fmt,geometry in FORMATS.items():
            desc={"source":"screen","format":fmt}
            class Viewer:
                local=desc
                last_poll=time.monotonic()
                last_stamp=-1
                error=""
                count=0
                started=None
                def stop(self): self.local=None
                def put(self,stamp,data):
                    if self.count==0:
                        assert keyframe(data,fmt)
                        self.started=time.monotonic()
                    assert stamp>self.last_stamp
                    self.last_stamp=stamp
                    self.last_poll=time.monotonic()
                    self.count+=1
                    if self.last_poll-self.started>=1.5: self.stop()
            async def approve(args):
                self.assertEqual(args[0],"/usr/bin/zenity")
                return b"desktop\n"
            view=Viewer()
            with patch.object(air_capture,"selection",approve), patch.object(air_capture,"capabilities",return_value={"screen":True}):
                await asyncio.wait_for(air_capture.run(view,desc,geometry,None,"",MAX_FRAME),18)
            self.assertFalse(view.error,view.error)
            self.assertGreaterEqual(view.count,5)
            print(fmt,"native captured",view.count,"frames in",round(view.last_poll-view.started,2),"seconds",flush=True)


if __name__=="__main__":
    unittest.main()

