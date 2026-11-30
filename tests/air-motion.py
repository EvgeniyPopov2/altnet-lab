"""Передача разных кадров, изменение профиля и отклонение повреждённого заголовка VP8."""
import asyncio
import io
import os
from pathlib import Path
import sys
import unittest

from PIL import Image, ImageDraw

sys.path.insert(0,os.environ.get("ALTNET_TEST_LINUX",str(Path(__file__).resolve().parents[1]/"browser/tor-browser/linux")))
import air_motion as motion


class Motion(unittest.IsolatedAsyncioTestCase):
    async def test_real_encoder_decoder_and_profile_changes(self):
        async with motion.codec_worker("encode") as encode, motion.codec_worker("decode") as decode:
            previous = None
            inter = 0
            for n, mode in enumerate([1]*12 + [0]*5 + [1]*4):
                image = Image.new("RGB",(640,360),"red")
                ImageDraw.Draw(image).rectangle((n*12,80,n*12+100,190),fill="blue")
                source = io.BytesIO()
                image.save(source,"JPEG")
                packet = await encode(mode,source.getvalue())
                self.assertTrue(motion.valid_packet(packet,mode,mode!=previous))
                if packet[0] & 1:
                    inter += 1
                    self.assertFalse(motion.valid_packet(packet,mode,True))
                else:
                    self.assertFalse(motion.valid_packet(packet[:6]+b"\xff\xff"+packet[8:],mode,False))
                jpeg = await decode(mode,packet)
                with Image.open(io.BytesIO(jpeg)) as picture:
                    self.assertEqual(picture.size,motion.MODES[mode][:2])
                    r,g,b=picture.getpixel((int((n*12+50)*picture.width/640),picture.height//3))
                    self.assertGreater(b,max(r,g)+100)
                previous = mode
            self.assertGreater(inter,12)

    async def test_reject_invalid_mode_and_length(self):
        self.assertFalse(motion.valid_packet(bytes(20),len(motion.MODES),True))
        self.assertFalse(motion.valid_packet(bytes(motion.WIRE_LIMIT+1),0,True))


if __name__ == "__main__":
    unittest.main()
