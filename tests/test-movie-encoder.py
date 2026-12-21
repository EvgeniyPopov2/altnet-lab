"""Ubuntu: выбор качества, изоляция, разделение кадров и звука в реальных WebM."""
import array
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'browser/tor-browser/linux'))
sys.path.insert(1, str(Path(__file__).resolve().parents[1] / 'scripts'))
import movie_encoder as enc


def heights(w=1920, h=1080, seconds=4, cores=4, ram=4096, room=enc.LIMIT, ceiling=1080):
    return [v['height'] for v in enc.pick(w, h, seconds, cores, ram*enc.MIB, room, ceiling)]


class Policy(unittest.TestCase):
    def test_front_index_budget(self):
        self.assertGreaterEqual(enc.index_space(52),26*32)
        self.assertLessEqual(enc.index_space(3600),128*1024)
        self.assertEqual(enc.index_space(86400),0)

    def test_parallel_budget_and_device(self):
        levels=enc.pick(1920,1080,52,4,6144*enc.MIB,enc.LIMIT,1080)
        plan=lambda cores=4,limit=enc.LIMIT:enc.parallel_limits(levels,52,cores,limit)
        with patch.object(enc,"available",return_value=5120*enc.MIB),patch.object(enc,"power_ready",return_value=True):
            caps=plan()
            self.assertEqual(len(caps),3)
            self.assertTrue(all(c>0 for c in caps))
            self.assertLessEqual(sum(caps),enc.LIMIT)
            self.assertEqual(plan(limit=sum(caps)-1),[])
            self.assertEqual(plan(cores=3),[])
            self.assertEqual(enc.parallel_limits(levels[:1],52,4,enc.LIMIT),[])
            with patch.object(enc,"available",return_value=3400*enc.MIB):
                self.assertEqual(plan(),[])
            with patch.object(enc,"power_ready",return_value=False):
                self.assertEqual(plan(),[])

    def test_power_and_temperature(self):
        for battery,temp,ready in [((None,None),None,True),((90,True),42,False),
                                    ((80,False),80,False),((70,None),45,False),((55,False),79,True)]:
            with patch("network_store.battery_state",return_value=battery),patch("network_store.temperature",return_value=temp):
                self.assertEqual(enc.power_ready(),ready)
        with patch("network_store.battery_state",side_effect=OSError):
            self.assertFalse(enc.power_ready())

    def test_device(self):
        self.assertEqual(heights(), [360, 720, 1080])
        for cores, ram, levels in [(3, 4096, [360, 720]), (4, 2999, [360, 720]),
                                   (1, 4096, [360]), (8, 1399, [360])]:
            self.assertEqual(heights(cores=cores, ram=ram), levels)

    def test_source_and_ceiling(self):
        self.assertEqual(heights(w=3840,h=2160,ceiling=2160),[360,1080,2160])
        self.assertEqual(heights(h=480), [360, 480])
        self.assertEqual(heights(w=321, h=181), [180])
        self.assertEqual(heights(ceiling=360), [360])
        self.assertEqual(heights(ceiling=720), [360, 720])

    def test_budget(self):
        self.assertEqual(heights(room=enc.MIB), [360])
        with self.assertRaisesRegex(enc.Rejected, 'space'):
            heights(room=100)

    def test_invalid(self):
        for where in [dict(h=0), dict(w=8193), dict(seconds=float('nan')),
                      dict(seconds=1.99), dict(seconds=86401)]:
            with self.assertRaises(enc.Rejected):
                heights(**where)
        for override in [dict(container='url'), dict(size=enc.LIMIT+1), dict(size=True),
                         dict(budget=-1), dict(ceiling=4320)]:
            with self.assertRaisesRegex(enc.Rejected, 'invalid'):
                enc.Encoder(dict(size=3, container='mp4', budget=enc.LIMIT, ceiling=720) | override)

    def test_no_fallback_to_unisolated_tools(self):
        with patch.object(enc.os, 'access', return_value=False):
            with self.assertRaisesRegex(enc.Rejected, 'tools'):
                enc.Encoder(dict(size=3, container='mp4', budget=enc.LIMIT, ceiling=720))
        for tool in ['ffmpeg', 'ffprobe']:
            cmd=enc.sandbox(tool)
            self.assertEqual(cmd[0], '/usr/bin/bwrap')
            for flag in ['--clearenv', '--unshare-all', '--die-with-parent']:
                self.assertIn(flag, cmd)
            self.assertNotIn('--share-net', cmd)
            self.assertNotIn('/home', cmd)
        with self.assertRaises(enc.Rejected):
            enc.sandbox('/bin/sh')
        with self.assertRaises(enc.Rejected):
            enc.input_args('https')


class RealClips(unittest.TestCase):
    def open(self, data, container='mp4', ceiling=360):
        job=enc.Encoder(dict(size=len(data), container=container, ceiling=ceiling, budget=enc.LIMIT))
        self.addCleanup(job.close)
        for off in range(0, len(data), enc.CHUNK):
            job.push(data[off:off+enc.CHUNK])
        return job

    def clip(self, audio=True):
        with tempfile.TemporaryFile(dir='/dev/shm') as out:
            source=['/usr/bin/ffmpeg','-nostdin','-v','error','-f','lavfi','-i','testsrc2=s=1280x720:r=24:d=4']
            if audio:
                source+=['-f','lavfi','-i','sine=frequency=440:duration=4','-c:a','aac']
            subprocess.run(source+['-threads','2','-c:v','libx264' if audio else 'libvpx',
                                   '-metadata','title=source-only-metadata','-metadata:s:v:0','handler_name=private-video',
                                   '-metadata:s:a:0','handler_name=private-sound','-metadata','comment=private-comment','-f','mp4' if audio else 'webm',
                                   '-y','/proc/self/fd/1'], stdout=out, check=True, timeout=30)
            out.seek(0)
            return out.read()

    def finish(self, job):
        deadline=time.monotonic()+60
        while not (row:=job.poll())['sizes']:
            self.assertLess(time.monotonic(),deadline)
            time.sleep(.08)
        return row

    def test_nonvideo(self):
        job=self.open(b'no video')
        with self.assertRaises(enc.Rejected):
            job.read()
        with self.assertRaises(enc.Rejected):
            job.push(b'x')
        with self.assertRaisesRegex(enc.Rejected, 'decode'):
            job.poll()

    def test_audio_timing_and_metadata(self):
        job=self.open(self.clip(), ceiling=720)
        row=self.finish(job)
        self.assertEqual(row['levels'], heights(w=1280,h=720,cores=job.cores,ram=job.memory/enc.MIB,
                                                room=job.budget,ceiling=720))
        for f, height in zip(job.files,row['levels']):
            w,h,duration,fps=enc.inspect(f,'webm')
            self.assertEqual((w,h,fps),(height*16//9,height,24))
            self.assertAlmostEqual(duration,4,delta=.1)
            f.seek(0)
            encoded=f.read()
            for tag in (b'source-only-metadata', b'private-video', b'private-sound', b'private-comment'):
                self.assertNotIn(tag, encoded)
            self.assertIn(b'V_VP9',encoded[:4096])
            # Точка входа Cues в SeekHead и сам индекс должны предшествовать первому кластеру.
            first_cluster=encoded.index(bytes.fromhex('1f43b675'))
            self.assertGreaterEqual(encoded[:first_cluster].count(bytes.fromhex('1c53bb6b')),2)
            f.seek(0)
            info=json.loads(subprocess.check_output(['/usr/bin/ffprobe','-v','error','-select_streams','v:0',
                                                     '-show_entries','packet=pts_time,flags','-of','json',
                                                     '/proc/self/fd/0'],stdin=f,timeout=10))
            keys=[float(p['pts_time']) for p in info['packets'] if 'K' in p['flags']]
            self.assertEqual(len(keys),2)
            for key,expected in zip(keys,(0,2)):
                self.assertAlmostEqual(key,expected,delta=.04)
            f.seek(0)
            pcm=subprocess.check_output('/usr/bin/ffmpeg -v error -i /proc/self/fd/0 -map 0:a:0 -f s16le -ac 1 -ar 48000 pipe:1'.split(),
                                        stdin=f,timeout=10)
            samples=array.array('h',pcm)
            self.assertAlmostEqual(len(samples)/48000,4,delta=.1)
            for second in range(4):
                part=samples[second*48000:(second+1)*48000]
                self.assertGreater(max(part),500)
                self.assertAlmostEqual(sum(a<=0<b for a,b in zip(part,part[1:])),440,delta=8)
            f.seek(0)
        self.assertEqual(sum(len(job.read()) for _ in range(sum((s+enc.CHUNK-1)//enc.CHUNK for s in row['sizes']))),
                         sum(row['sizes']))
        with self.assertRaises(enc.Rejected):
            job.read()

    def test_silent_webm(self):
        job=self.open(self.clip(audio=False), container='webm')
        self.assertEqual(self.finish(job)['levels'],[360])
        self.assertEqual(enc.inspect(job.files[0],'webm')[:2],(640,360))

    def test_parallel_read_and_retry(self):
        # Имитируем исчерпание доли большой версии, не меняя общую квоту.
        for retry in (False,True):
            job=self.open(self.clip(),ceiling=720)
            job.cores=4
            caps=[4*enc.MIB,65536 if retry else 4*enc.MIB]
            with patch.object(enc,"parallel_limits",return_value=caps),patch.object(enc,"power_ready",return_value=True):
                status=job.poll()
                self.assertEqual(status["active"],[360,720])
                self.assertLessEqual(sum(t["room"] for t in job.running.values()),job.budget)
                with self.assertRaises(enc.Rejected):
                    job.read()
                result=self.finish(job)
                self.assertEqual(job.serial,retry)
                self.assertEqual(result["levels"],[360,720])
                self.assertEqual(result["completed"],2)
                self.assertEqual([enc.inspect(f,"webm")[1] for f in job.files],[360,720])
                self.assertLessEqual(sum(result["sizes"]),job.budget)
                self.assertTrue(job.source.closed)
                self.assertEqual(job.running,{})

    def test_parallel_cancel(self):
        job=self.open(self.clip(),ceiling=720)
        job.cores=4
        with patch.object(enc,"parallel_limits",return_value=[4*enc.MIB]*2),patch.object(enc,"power_ready",return_value=True):
            job.poll()
        children=[task["child"] for task in job.running.values()]
        self.assertEqual(len(children),2)
        job.close()
        self.assertTrue(all(child.poll() is not None and child.stderr.closed for child in children))
        self.assertTrue(job.source.closed and all(f.closed for f in job.files))

    def test_stop(self):
        job=self.open(self.clip())
        job.poll()
        child=job.running[0]["child"]
        job.close()
        self.assertIsNotNone(child.poll())
        self.assertTrue(job.source.closed and all(f.closed for f in job.files))


if __name__ == '__main__':
    unittest.main()
