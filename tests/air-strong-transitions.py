"""Causal record-index regressions, without DSP or native model execution."""
import asyncio
import ast
from collections import deque
from pathlib import Path
import runpy
import struct
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

HERE = Path(__file__).resolve().parent
API = runpy.run_path(str(HERE.parent/'optional/strong/src/air_strong.py'))
Pipeline = API['StrongPipeline']
ZERO = bytes(1920)


def record(index):
    return struct.pack('<960h', *range(index*960,index*960+960))


def transform(pcm, mode):
    # Different signs make selecting the wrong preset observable per sample.
    if pcm==ZERO:return ZERO
    if mode=='strong': return bytes(x^0x55 for x in pcm)
    if mode=='balanced': return bytes(x^0xaa for x in pcm)
    return pcm


class Filter:
    def __init__(self): self.mode='off'; self.reset()
    def reset(self): self.previous=ZERO
    def configure(self,mode):
        if self.mode!=mode:self.reset()
        self.mode=mode
    def process(self,pcm):
        if self.mode in ('off','music'):return pcm
        result,self.previous=self.previous,transform(pcm,self.mode)
        return result


class Worker:
    def __init__(self,ready=True):
        self.ready=ready;self.failed=False;self.reason='ready' if ready else 'loading'
        self.gate=None;self.entered=asyncio.Event();self.closed=False;self.calls=0;self.preloads=0;self.reset()
    def reset(self):self.queue=deque([ZERO]*3)
    async def preload(self):self.preloads+=1;self.ready=True;return True
    async def process(self,pcm):
        self.calls+=1;self.entered.set()
        if self.gate is not None:await self.gate.wait()
        self.queue.append(transform(pcm,'strong'));return self.queue.popleft()
    def status(self):return dict(ready=self.ready,failed=self.failed,reason=self.reason,ownedProcessPending=not self.closed)
    async def close(self):self.closed=True;self.ready=False


class Transitions(unittest.IsolatedAsyncioTestCase):
    async def test_timeout_mid_word_returns_exact_aligned_rn_not_dry(self):
        w=Worker();p=Pipeline(Filter,w);p.configure('strong');seen=[]
        for i in range(20):
            if i==10:w.failed=True;w.ready=False;w.reason='record-failed'
            value,hint=await p.process(record(i));seen.append(value)
            if i>=10:self.assertFalse(hint)
        expected=[ZERO]*3+[transform(record(i),'strong') for i in range(17)]
        self.assertEqual(seen,expected)
        self.assertEqual(p.status()['backend'],'rnnoise-fallback')

    async def test_mode_switches_keep_continuous_source_indices(self):
        w=Worker();p=Pipeline(Filter,w);modes=['strong']*5+['off']*4+['balanced']*4+['music']*4+['strong']*8
        seen=[];hints=[]
        for i,mode in enumerate(modes):
            p.configure(mode);value,hint=await p.process(record(i));seen.append(value);hints.append(hint)
        self.assertEqual(seen,[ZERO]*3+[transform(record(i),modes[i]) for i in range(len(modes)-3)])
        self.assertTrue(all(not hint or modes[i-3]=='strong' for i,hint in enumerate(hints)))

    async def test_late_preload_never_switches_a_continuous_word(self):
        w=Worker(False);p=Pipeline(Filter,w);p.configure('strong');seen=[]
        for i in range(20):
            if i==9:await p.preload()
            seen.append((await p.process(record(i)))[0])
        self.assertEqual(seen,[ZERO]+[transform(record(i),'strong') for i in range(19)])
        self.assertEqual(w.calls,0);self.assertTrue(p.status()['activationPending'])
        p.reset();self.assertEqual((await p.process(record(21)))[0],ZERO);self.assertEqual(w.calls,1)

    async def test_separate_off_balanced_music_epochs_equal_original(self):
        for mode in ('off','balanced','music'):
            w=Worker();p=Pipeline(Filter,w);p.configure(mode);old=Filter();old.configure(mode)
            for i in range(12):self.assertEqual(await p.process(record(i)),(old.process(record(i)),False))
            self.assertEqual(w.calls,0);self.assertIsNone(p.status()['fixedTimelineSamples'])

    async def test_reset_while_worker_awaiting_revokes_all_history(self):
        w=Worker();w.gate=asyncio.Event();p=Pipeline(Filter,w);p.configure('strong')
        task=asyncio.create_task(p.process(record(10)));await w.entered.wait();p.reset();w.gate.set()
        self.assertIsNone(await task)
        self.assertEqual([x for x in p.raw],[ZERO]*3)
        self.assertEqual((await p.process(record(20)))[0],ZERO)

    async def test_device_or_scope_revocation_drops_pending_output(self):
        w=Worker();w.gate=asyncio.Event();p=Pipeline(Filter,w);p.configure('strong');active=True
        task=asyncio.create_task(p.process(record(1),lambda:active));await w.entered.wait();active=False;w.gate.set()
        self.assertIsNone(await task)

    async def test_close_reaps_and_never_returns_late_record(self):
        w=Worker();w.gate=asyncio.Event();p=Pipeline(Filter,w);p.configure('strong')
        task=asyncio.create_task(p.process(record(1)));await w.entered.wait();await p.close();w.gate.set()
        self.assertIsNone(await task);self.assertTrue(w.closed);self.assertIsNone(await p.process(record(2)))

    async def test_legacy_immediate_rn_fallback_negative_loses_40ms(self):
        # Old naive handoff is a deliberate negative: model60 -> RN20.
        rn=Filter();rn.configure('strong');w=Worker();got=[]
        for i in range(16):
            direct=rn.process(record(i));model=await w.process(record(i));got.append(model if i<9 else direct)
        expected=[ZERO]*3+[transform(record(i),'strong') for i in range(13)]
        self.assertNotEqual(got,expected);self.assertEqual(got[9],transform(record(8),'strong'))
        self.assertEqual(expected[9],transform(record(6),'strong'))

    async def test_startup_failure_uses_stock_rn_delay_and_bytes(self):
        w=Worker(False);w.failed=True;p=Pipeline(Filter,w);p.configure('strong');old=Filter();old.configure('strong')
        for i in range(12):self.assertEqual(await p.process(record(i)),(old.process(record(i)),False))
        self.assertFalse(p.armed)

    async def test_only_one_record_in_flight(self):
        w=Worker();w.gate=asyncio.Event();p=Pipeline(Filter,w);p.configure('strong')
        task=asyncio.create_task(p.process(record(0)));await w.entered.wait()
        with self.assertRaises(RuntimeError):await p.process(record(1))
        w.gate.set();await task

    async def test_late_ready_activates_at_proved_pause_without_lost_word(self):
        w=Worker(False);p=Pipeline(Filter,w);p.configure('strong');seen=[]
        source=[record(i) for i in range(5)]+[ZERO]*8+[record(i) for i in range(10,17)]+[ZERO]*5
        for i,frame in enumerate(source):
            if i==2:await p.preload()
            seen.append((await p.process(frame))[0])
        self.assertEqual([x for x in seen if x!=ZERO],[transform(x,'strong') for x in source if x!=ZERO])
        self.assertTrue(p.armed);self.assertEqual(p.status()['safePauseStarts'],1)
        self.assertGreaterEqual(p.status()['lastSafePauseRecord'],9)

    async def test_quiet_nonzero_and_background_never_authorize_pause(self):
        for frame in (b'\1\0'*960,b'\xff\xff'*960,ZERO[:-2]+b'\1\0'):
            w=Worker(False);p=Pipeline(Filter,w);p.configure('strong')
            await p.process(record(0));await p.preload()
            for _ in range(20):await p.process(frame)
            self.assertFalse(p.armed);self.assertEqual(w.calls,0);self.assertTrue(p.status()['activationPending'])

    async def test_zero_input_but_rn_tail_is_not_a_proved_pause(self):
        w=Worker(False);p=Pipeline(Filter,w);p.configure('strong');await p.process(record(1));await p.preload()
        p.baseline.process=lambda pcm:record(1)
        for _ in range(10):await p.process(ZERO)
        self.assertFalse(p.armed);self.assertEqual(p.status()['strictPauseFrames'],0)


def classes(baseline=False, codec=None):
    path=HERE/'fixtures/strong/voice-stock.py' if baseline else HERE.parent/'browser/tor-browser/linux/voice_transport.py'
    tree=ast.parse(path.read_text(encoding='utf-8'))
    class Meter:
        def __init__(self):self.frames=[];self.distant_video=True
        def feed(self,pcm,*unused):self.frames.append(pcm)
        def reset(self):self.frames=[]
        def snapshot(self):return 0,False
    ns=dict(asyncio=asyncio,struct=struct,_AUDIO_TRACE=None,MicrophoneFilter=Filter,Meter=Meter,
            Opus=codec,VoiceError=ValueError,_optional_strong_factory=lambda:None)
    exec(compile(ast.Module(body=[n for n in tree.body if isinstance(n,ast.ClassDef) and n.name in ('Session','Room')],type_ignores=[]),str(path),'exec'),ns)
    return ns


class WireCodec:
    def __init__(self,**unused):self.hints=[];self.frames=[]
    def strong_hint(self,value):self.hints.append(value)
    def encode(self,pcm):self.frames.append(pcm);return pcm
    def close(self):pass


class ActualPaths(unittest.IsolatedAsyncioTestCase):
    async def test_no_preload_for_normal_modes_one_for_first_active_strong(self):
        for mode in ('off','balanced','music'):
            w=Worker(False);ns=classes();s=ns['Session'](strong_factory=lambda f:Pipeline(f,w));s.phase='connected';s.devices=object()
            s.noise.configure(mode)
            for i in range(5):await s.filter_microphone(record(i),s.devices,None,s.noise_scope(s.devices))
            await asyncio.sleep(0);self.assertEqual(w.preloads,0);self.assertIsNone(s.strong_loading)
            s.noise.configure('strong');task=s.strong_loading;self.assertIsNotNone(task)
            await asyncio.sleep(0);s.noise.configure('strong');s.ensure_strong_preload()
            self.assertIs(task,s.strong_loading);self.assertEqual(w.preloads,1)
            await s.leave();self.assertTrue(w.closed);self.assertIsNone(s.strong_loading)

    async def test_idle_strong_selection_waits_for_active_call(self):
        w=Worker(False);ns=classes();s=ns['Session'](strong_factory=lambda f:Pipeline(f,w));s.noise.configure('strong')
        await asyncio.sleep(0);self.assertEqual(w.preloads,0)
        s.phase='waiting';s.ensure_strong_preload();await asyncio.sleep(0);self.assertEqual(w.preloads,1)
        await s.leave();self.assertTrue(w.closed)

    async def session_output(self, *, mode, baseline=False, worker=None, count=18, mutate=None):
        ns=classes(baseline)
        if worker is None:s=ns['Session']()
        else:s=ns['Session'](strong_factory=lambda factory:Pipeline(factory,worker))
        s.noise.configure(mode);s.phase='connected';source=asyncio.Queue();codec=WireCodec();done=asyncio.Event();frames=[]
        waiting_for_more=asyncio.Event()
        for i in range(count):source.put_nowait(record(i))
        async def read():
            if mutate:mutate(s,len(frames))
            if source.empty():waiting_for_more.set()
            return await source.get()
        s.devices=SimpleNamespace(read=read,mute=Mock())
        def write(raw):
            self.assertEqual(struct.unpack('!H',raw[:2])[0],len(raw)-2);frames.append(raw[2:])
            if len(frames)==count:done.set()
        async def drain():await asyncio.sleep(0)
        task=asyncio.create_task(s.send(SimpleNamespace(write=write,drain=drain),codec))
        try:
            await asyncio.wait_for(done.wait(),1)
            # Cancel inside the real pending capture read, not in the Py3.10
            # wait_for race where a completed drain can consume cancellation.
            await asyncio.wait_for(waiting_for_more.wait(),1)
        finally:
            task.cancel();await asyncio.wait_for(asyncio.gather(task,return_exceptions=True),1)
        return frames,codec,s

    async def test_actual_default_send_matches_installed_bytes_all_modes(self):
        for mode in ('off','music','balanced','strong'):
            a,_,_=await self.session_output(mode=mode,baseline=True)
            b,_,_=await self.session_output(mode=mode)
            self.assertEqual(a,b)

    async def test_actual_send_timeout_uses_continuous_rn_and_auto_hint(self):
        w=Worker()
        def mutate(session,index):
            if index==10:w.failed=True;w.ready=False;w.reason='record-failed'
        got,codec,s=await self.session_output(mode='strong',worker=w,mutate=mutate)
        self.assertEqual(got,[ZERO]*3+[transform(record(i),'strong') for i in range(15)])
        self.assertTrue(all(not x for x in codec.hints[10:]))
        self.assertEqual(s.state()['noiseProcessing']['backend'],'rnnoise-fallback')

    async def test_actual_send_late_ready_matches_stock_until_next_epoch(self):
        w=Worker(False)
        def mutate(session,index):
            if index==6:w.ready=True;w.reason='ready'
        got,codec,s=await self.session_output(mode='strong',worker=w,mutate=mutate)
        original,_,_=await self.session_output(mode='strong',baseline=True)
        self.assertEqual(got,original);self.assertEqual(w.calls,0);self.assertTrue(s.noise.status()['activationPending'])

    async def test_actual_send_mute_while_model_pending_never_encodes_it(self):
        w=Worker();w.gate=asyncio.Event();ns=classes();s=ns['Session'](strong_factory=lambda f:Pipeline(f,w));s.noise.configure('strong');s.phase='connected'
        codec=WireCodec();draining=asyncio.Event();writes=[]
        async def read():return record(2)
        async def drain():draining.set();await asyncio.Event().wait()
        s.devices=SimpleNamespace(read=read,mute=Mock())
        task=asyncio.create_task(s.send(SimpleNamespace(write=writes.append,drain=drain),codec))
        await w.entered.wait();s.mute(True);w.gate.set();await asyncio.wait_for(draining.wait(),.5)
        task.cancel();await asyncio.gather(task,return_exceptions=True)
        self.assertEqual(codec.frames,[]);self.assertTrue(all(x==b'\0\0' for x in writes))

    async def test_new_device_flushes_old_armed_history(self):
        w=Worker();ns=classes();s=ns['Session'](strong_factory=lambda f:Pipeline(f,w));s.noise.configure('strong');s.phase='connected'
        first=object();s.devices=first
        for i in range(7):await s.filter_microphone(record(i),first,None,s.noise_scope(first))
        second=object();s.devices=second
        for i in range(3):self.assertEqual((await s.filter_microphone(record(20+i),second,None,s.noise_scope(second)))[0],ZERO)
        self.assertEqual((await s.filter_microphone(record(23),second,None,s.noise_scope(second)))[0],transform(record(20),'strong'))

    async def test_actual_room_fanout_filters_once_and_revokes_old_member(self):
        w=Worker();w.gate=asyncio.Event();ns=classes(codec=WireCodec);s=ns['Session'](strong_factory=lambda f:Pipeline(f,w));s.noise.configure('strong');s.phase='connected'
        room=ns['Room'](s,([({'selfName':'synthetic'},)],b''));s.room=room
        queues=[asyncio.Queue(maxsize=28) for _ in range(2)]
        for i,q in enumerate(queues):room.members[str(i)]=('synthetic',SimpleNamespace(distant_video=True),q)
        capture=asyncio.Queue();capture.put_nowait(record(1));s.devices=SimpleNamespace(read=capture.get,mute=Mock());room.ready.set()
        task=asyncio.create_task(room.broadcast());await w.entered.wait()
        room.members['0']=('synthetic',SimpleNamespace(distant_video=True),asyncio.Queue(maxsize=28))
        w.gate.set();await asyncio.sleep(0);await asyncio.sleep(0)
        self.assertTrue(all(q.empty() for q in queues))
        # A fresh record uses the new scope, has no old delayed PCM, and fans out once.
        capture.put_nowait(record(2))
        result=await asyncio.wait_for(queues[1].get(),.5)
        self.assertEqual(result,struct.pack('!H',1920)+ZERO);self.assertEqual(w.calls,2)
        task.cancel();await asyncio.gather(task,return_exceptions=True)


if __name__=='__main__':unittest.main()
