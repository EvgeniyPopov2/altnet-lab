"""AltNet Призма 1 — эталонная реконструкция, ограничения и восстановление."""
import asyncio
import struct
from pathlib import Path
import runpy
import sys
import hashlib
import base64
import json
import unittest
import zlib

import numpy as np

prism = runpy.run_path(str(Path(__file__).resolve().parents[1]/"browser/tor-browser/linux/air_prism.py"))
sizes = {(256,144),(640,360),(1280,720),(1920,1080)}
anchor = prism["ANCHOR"]


class ExactScreen(unittest.TestCase):
    def test_exact_rgb_at_all_resolutions_and_scroll(self):
        for w,h in sorted(sizes):
            with self.subTest(w=w,h=h):
                rng = np.random.default_rng(42)
                a = rng.integers(0,256,(h,w,3),dtype=np.uint8)
                packet = prism["exact"](a,17)
                first = prism["restore"](packet,17,sizes)
                self.assertTrue(np.array_equal(a,first))
                b = prism["shifted"](a,-4)
                b[-4:,:,:] = (1,127,254)
                delta = prism["exact"](b,50,a,17)
                self.assertLess(len(delta),len(packet)//10)
                self.assertTrue(np.array_equal(b,prism["restore"](delta,50,sizes,first,17)))
                same = prism["exact"](b,80,b,50)
                self.assertEqual(len(same),22)
                self.assertTrue(np.array_equal(b,prism["restore"](same,80,sizes,b,50)))
                with self.assertRaises(ValueError):
                    prism["restore"](same,80,sizes,first,17)
                self.assertTrue(np.array_equal(b,prism["restore"](prism["exact"](b,95),95,sizes)))

    @unittest.skipUnless(prism["_zstd"](),"Нет системной libzstd")
    def test_zstd_negotiation_and_bounded_local_conversion(self):
        a=np.zeros((144,256,3),dtype=np.uint8)
        a[30:68,16:145]=(21,170,252)
        packet=prism["exact"](a,17,zstd_limit=96*1024-22)
        self.assertTrue(packet[3]&128)
        portable=prism["panel_record"](packet,sizes,96*1024)
        self.assertFalse(portable[3]&128)
        self.assertTrue(np.array_equal(a,prism["restore"](portable,17,sizes)))
        for damaged in (packet+b"z",packet[:-1],packet[:22]+prism["zstd_pack"](b"short")):
            with self.assertRaises(ValueError):
                prism["panel_record"](damaged,sizes,96*1024)
        with self.assertRaises(ValueError):
            prism["panel_record"](packet,sizes,22)

    @unittest.skipUnless(prism["_zstd"](), "Нет системной libzstd")
    def test_scattered_changes_and_panel_compatibility(self):
        rng = np.random.default_rng(73)
        base = rng.integers(0, 256, (144, 256, 3), dtype=np.uint8)
        updated = base.copy()
        for x,y in ((1,1),(82,41),(145,92),(236,130)):
            updated[y:y+5,x:x+3] ^= 235
        old = prism["exact"](updated, 2, base, 1, 96000)
        packet = prism["exact"](updated, 2, base, 1, 96000, True)
        self.assertEqual(packet[3], 128 | prism["TILE_DELTA"])
        self.assertLess(len(packet),len(old))
        portable = prism["panel_record"](packet, sizes, 96000)
        self.assertEqual(portable[3], prism["XOR_DELTA"])
        self.assertTrue(np.array_equal(updated, prism["restore"](portable, 2, sizes, base, 1)))
        with self.assertRaises(ValueError):
            prism["restore"](packet, 2, sizes, base, 0)
        with self.assertRaises(ValueError):
            prism["panel_record"](packet, sizes, len(portable)-1)

    @unittest.skipUnless(prism["_zstd"](), "Нет системной libzstd")
    def test_malformed_tile_lists(self):
        header = prism["MEDIA"].pack(prism["MAGIC"], 138) + prism["REGION"].pack(256,144,1,0,1,1,17,9)
        def record(ids, pixels, count=None):
            encoded = struct.pack("!" + "H"*len(ids), *ids)
            return header + struct.pack("!H", len(ids) if count is None else count) + prism["zstd_pack"](encoded+pixels)
        good = record([0], bytes([1])*192)
        for packet in (good[:3]+bytes([10])+good[4:],good[:-1],good+b"x",
                       record([0], bytes(192), 0),record([0],bytes(192),513),
                       record([0],bytes(191)),record([0,0],bytes(384)),record([2,1],bytes(384)),
                       record([6],bytes(192)),record([5], bytes([1])*192)):
            with self.subTest(length=len(packet)), self.assertRaises(ValueError):
                prism["panel_record"](packet, sizes, 96000)
        self.assertEqual(prism["panel_record"](good, sizes, 96000)[3], prism["XOR_DELTA"])

    @unittest.skipUnless(prism["_zstd"](), "Нет системной libzstd")
    def test_tile_coordinates_channels_and_partial_edges(self):
        surface = np.zeros((144, 256, 3), dtype=np.uint8)
        expected = surface.copy()
        expected[4, 3] = (1, 2, 3)
        expected[12, 19] = (73, 127, 229)
        first = bytearray(192)
        first[:3] = bytes([1, 2, 3])
        last = bytearray(192)
        last[:3] = bytes([73, 127, 229])
        # Region (3,4) of size 17x9 has 3 columns. Tile 5 contains only its top left pixel.
        header = prism["MEDIA"].pack(prism["MAGIC"], 138) + prism["REGION"].pack(256,144,1,0,3,4,17,9)
        blocks = struct.pack("!HH", 0, 5) + first + last
        packet = header + struct.pack("!H", 2) + prism["zstd_pack"](blocks)
        restored = prism["restore"](packet, 2, sizes, surface, 1)
        self.assertTrue(np.array_equal(restored, expected))

    def test_invalid_headers_and_deflate_output(self):
        a = np.zeros((144,256,3),dtype=np.uint8); good=prism["exact"](a,1)
        for bad in (b"",b"ZZ"+good[2:],good[:10],good[:22]+zlib.compress(bytes(256*144*3+1)),
                    good[:22]+zlib.compress(b"small"),good+b"x",good[:-1],good[:4]+b"\xff\xff"+good[6:]):
            with self.subTest(length=len(bad)), self.assertRaises((ValueError,zlib.error)):
                prism["restore"](bad,1,sizes)
        with self.assertRaises(ValueError):
            prism["inspect_record"](prism["motion"](b"sample",True),sizes,lambda _:False)

    def test_stable_text_can_pay_for_a_larger_independent_frame(self):
        # Hard-to-compress glyph detail fills a small portion of an otherwise quiet window.
        rng = np.random.default_rng(53)
        image = np.zeros((144,256,3), dtype=np.uint8)
        image[12:22,16:145] = rng.integers(0,256,(10,129,3),dtype=np.uint8)
        state = prism["ScreenEncoder"](allow_zstd=bool(prism["_zstd"]()))
        def choose(frame, stamp):
            return state.choose(frame, stamp, False, 32000, 15, 96*1024)
        self.assertIsNone(choose(image, 0))
        self.assertIsNone(choose(image, 150))
        key = choose(image, 250)
        self.assertIsNotNone(key)
        self.assertTrue(3000 < len(key) <= 6000)
        restored = prism["restore"](key,250,sizes)
        self.assertTrue(np.array_equal(restored,image))
        edit = image.copy()
        edit[126:130,55:58] = (235,151,18)
        delta = choose(edit, 320)
        self.assertTrue(np.array_equal(edit,prism["restore"](delta,320,sizes,restored,250)))
        motion = rng.integers(0,256,image.shape,dtype=np.uint8)
        self.assertIsNone(choose(motion, 420))
        self.assertIsNone(choose(motion, 1500))

    def test_switches_only_to_an_independent_picture(self):
        w,h=256,144
        state=prism["ScreenEncoder"]()
        text=np.zeros((h,w,3),dtype=np.uint8)
        text[15:22,16:30]=(21,170,252)
        pick=lambda f,ms,key=False:state.choose(f,ms,key,32000,15,96*1024)
        self.assertIn(pick(text,0)[3],prism["KEYS"])
        updated=text.copy();updated[16:19,32:36]=255
        self.assertNotIn(pick(updated,70)[3],prism["KEYS"])
        photo=np.random.default_rng(2).integers(0,256,(h,w,3),dtype=np.uint8)
        self.assertIsNone(pick(photo,140))
        self.assertIsNone(pick(text,210))
        self.assertIn(pick(text,1200)[3],prism["KEYS"])
        self.assertIn(pick(text,1250,True)[3],prism["KEYS"])


class ReceivingEndpoint(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(prism["_zstd"](), "Нет системной libzstd")
    async def test_native_receiver_delivers_exact_pixels_to_panel_after_wire_conversion(self):
        endpoint = runpy.run_path(str(Path(__file__).with_name("air-tracks.py")))["endpoint"]
        peer = endpoint("b", "ab")
        def poll():
            return peer.snapshot(["720p30"], spatial=True, reserve_feedback=True, prism=True)
        poll()
        reader = asyncio.StreamReader()
        replies = asyncio.Queue()
        class Writer:
            def write(self, data): replies.put_nowait(data)
            async def drain(self): pass
            def close(self): pass

        desc = {"v":3, "id":"a"*32, "source":"screen", "format":"720p30", "codec":"altnet-prism-1"}
        task = asyncio.create_task(peer.receive("a", "room", desc, reader, Writer(), playout_events=True))
        try:
            self.assertEqual(await asyncio.wait_for(replies.get(), 2), b"A")
            tile = np.random.default_rng(42).integers(10,125,(8,8,3),dtype=np.uint8)
            frame = np.tile(tile, (18,32,1))
            frame[30:68,16:145] = (21,170,252)
            previous = None
            previous_stamp = anchor
            for stamp in (10, 110, 210, 310):
                if stamp == 110:
                    frame[90:98,70:120] = (201,13,91)
                if stamp == 310:
                    for x, y in ((1,1),(82,41),(145,92),(236,130)):
                        frame[y:y+5,x:x+3] ^= 235
                encoded = prism["exact"](frame, stamp, previous, previous_stamp,
                                         zstd_limit=96*1024-22, allow_tiles=True)
                if stamp == 310:
                    self.assertEqual(encoded[3], 128 | prism["TILE_DELTA"])
                reader.feed_data(struct.pack("!II", stamp, len(encoded)) + encoded)
                async def delivered():
                    while True:
                        view = poll()["tracks"].get("a")
                        if view and view["frames"]:
                            return view["frames"]
                        if task.done():
                            await task
                            raise AssertionError("Native receiver disconnected")
                        await asyncio.sleep(.01)
                items = await asyncio.wait_for(delivered(), 2)
                self.assertEqual([item["ms"] for item in items], [stamp])
                local = base64.b64decode(items[0]["data"], validate=True)
                self.assertFalse(local[3] & 128)
                previous = prism["restore"](local, stamp, sizes, previous, previous_stamp)
                previous_stamp = stamp
                self.assertTrue(np.array_equal(previous, frame))
            self.assertGreater(peer.stages["prismZstdReceived"], 0)
            self.assertEqual(peer.stages["prismExactReceived"], 4)
            self.assertEqual(peer.stages["tileReceived"], 1)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


def browser_vectors():
    w,h=256,144
    a=np.zeros((h,w,3),dtype=np.uint8)
    a[30:68,16:145]=(21,170,252)
    b=prism["shifted"](a,-4);b[90:98,70:120]=(201,13,91)
    last=None
    items=[]
    for stamp, pixels, parent in ((10,a,None),(20,b,10),(30,b,20),(40,a,None)):
        packet=prism["exact"](pixels,stamp,last if parent else None, parent if parent else anchor)
        items.append({"ms":stamp,"data":base64.b64encode(packet).decode(),
                      "sha256":hashlib.sha256(pixels.tobytes()).hexdigest()})
        last=pixels
    print(json.dumps(items))


if __name__=="__main__":
    if "--vectors" in sys.argv:browser_vectors()
    else:unittest.main()
