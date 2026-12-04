"""Actual source guards, owned voice lifetime and actual sender-loop controls."""
import array,ast,asyncio,copy,os,struct,time,unittest
from pathlib import Path
from types import SimpleNamespace

HERE=Path(__file__).resolve().parent
TREE=ast.parse((HERE/'air_tracks_candidate.py').read_bytes())
VOICE=ast.parse((HERE/'voice_transport_candidate.py').read_bytes())
env={'time':time,'array':array,'asyncio':asyncio,'_AUDIO_TRACE':None}
helper=next(n for n in VOICE.body if isinstance(n,ast.ClassDef) and n.name=='VoicePending')
exec(compile(ast.Module(body=[helper],type_ignores=[]),'<actual VoicePending>','exec'),env)
Pending=env['VoicePending']
room=next(n for n in VOICE.body if isinstance(n,ast.ClassDef) and n.name=='Room')
transmit=next(n for n in room.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='transmit')
exec(compile(ast.Module(body=[transmit],type_ignores=[]),'<actual Room.transmit>','exec'),env)

def dump(node):return ast.dump(node,include_attributes=False)

def normalize_voice(tree):
    tree=copy.deepcopy(tree)
    found=[n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='VoicePending'];assert len(found)==1
    tree.body.remove(found[0])
    owner=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='Room')
    fn=next(n for n in owner.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='transmit')
    assert len(fn.body)==3 and isinstance(fn.body[-1],ast.Try)
    assert [dump(n) for n in fn.body[:2]]==[dump(n) for n in ast.parse('pending = VoicePending(writer)\nmeter.voice_pending = pending').body]
    final=ast.parse('if getattr(meter, "voice_pending", None) is pending:\n    meter.voice_pending = None\npending.close()').body
    assert [dump(n) for n in fn.body[-1].finalbody]==[dump(n) for n in final]
    assert not fn.body[-1].handlers and not fn.body[-1].orelse
    fn.body=fn.body[-1].body
    return tree

def normalize_tracks(tree):
    tree=copy.deepcopy(tree)
    owner=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='Tracks')
    fn=next(n for n in owner.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='send')
    text='''voice_pending_deadline = time.monotonic() + 12.
pending_voice = getattr(member[1], "voice_pending", None)
if desc["source"] == "camera" and pending_voice is not None and pending_voice.blocked():
    if time.monotonic() >= voice_pending_deadline:
        raise asyncio.TimeoutError()
    await asyncio.sleep(.02)
    continue
'''
    keys={dump(n):0 for n in ast.parse(text).body}
    class Strip(ast.NodeTransformer):
        def generic_visit(self,node):
            key=dump(node)
            if isinstance(node,ast.stmt) and key in keys:keys[key]+=1;return None
            return super().generic_visit(node)
    Strip().visit(fn);assert set(keys.values())=={1}
    return tree

class Pure(unittest.TestCase):
    def test_native_current_protocol_offer_and_both_notice_sides_match(self):
        tree=ast.parse((HERE/'native.py').read_bytes())
        calls=[n for n in ast.walk(tree) if isinstance(n,ast.Call) and any(k.arg=='playout_events' and isinstance(k.value,ast.Constant) and k.value.value is True for k in n.keywords)]
        self.assertEqual(len(calls),2)
        self.assertEqual({n.func.attr for n in calls},{'receive','send'})
        comparisons=[n for n in ast.walk(tree) if isinstance(n,ast.Compare) and isinstance(n.left,ast.Name) and n.left.id=='value' and any(isinstance(c,ast.Dict) for c in n.comparators)]
        self.assertEqual(len(comparisons),1)
        self.assertEqual(ast.literal_eval(ast.Expression(comparisons[0].comparators[0].keys[1])),'trackPlayout')
    def fake(self,values):
        state={'now':0,'calls':0,'fd':3,'closed':False}
        sock=SimpleNamespace(fileno=lambda:state['fd'])
        writer=SimpleNamespace(get_extra_info=lambda key:sock,is_closing=lambda:state['closed'])
        obj=Pending(writer,clock=lambda:state['now']);iterator=iter(values)
        def sample():state['calls']+=1;return next(iterator)
        obj._sample=sample
        return obj,state
    def test_requires_two_real_positive_samples_then_two_zero(self):
        obj,s=self.fake([100,200,0,0]);answers=[]
        for i in range(4):s['now']=i*200_000_000;answers.append(obj.blocked())
        self.assertEqual(answers,[False,True,True,False])
    def test_no_inflight_rtt_or_video_socket_input(self):
        obj,s=self.fake([0]*3)
        obj.writer.rtt=20;obj.writer.inflight=10**9;obj.writer.videoNotSent=10**9
        for i in range(3):s['now']=i*200_000_000;self.assertFalse(obj.blocked())
    def test_poll_rate_is_at_most_five_per_second(self):
        obj,s=self.fake([1]*10)
        for i in range(1000):s['now']=i*1_000_000;obj.blocked()
        self.assertEqual(s['calls'],5)
    def test_stale_gap_does_not_confirm_old_positive(self):
        obj,s=self.fake([1,1]);self.assertFalse(obj.blocked());s['now']=1_000_000_000
        self.assertFalse(obj.blocked())
    def test_closed_changed_or_reused_socket_is_not_sampled(self):
        for condition in ('closed','fd','object'):
            obj,s=self.fake([1]);obj.blocked();s['now']=200_000_000
            if condition=='closed':s['closed']=True
            elif condition=='fd':s['fd']=-1
            else:obj.writer.get_extra_info=lambda key:object()
            self.assertFalse(obj.blocked());self.assertEqual(s['calls'],1)
    def test_ioctl_failure_clears_hold_without_breaking_media(self):
        obj,s=self.fake([1,1]);obj.blocked();s['now']=200_000_000;self.assertTrue(obj.blocked())
        def fail():raise OSError()
        obj._sample=fail;s['now']=400_000_000;self.assertFalse(obj.blocked());self.assertEqual(obj.errors,1)
    def test_close_releases_owned_refs_and_no_more_samples(self):
        obj,s=self.fake([1]);obj.close();self.assertFalse(obj.blocked());self.assertEqual(s['calls'],0)
    def test_exact_outside_scoped_ast(self):
        root=HERE.parents[1]
        if not (root/'browser/tor-browser/linux/voice_transport.py').is_file():root=HERE.parents[2]/'source'
        native=root/'browser/tor-browser/linux'
        self.assertEqual(dump(normalize_voice(VOICE)),dump(ast.parse((native/'voice_transport.py').read_bytes())))
        self.assertEqual(dump(normalize_tracks(TREE)),dump(ast.parse((native/'air_tracks.py').read_bytes())))
    def test_outside_matching_statement_is_not_silently_removed(self):
        mutated=copy.deepcopy(TREE)
        extra=ast.parse('def unrelated():\n    voice_pending_deadline = time.monotonic() + 12.').body[0]
        mutated.body.append(extra)
        self.assertNotEqual(dump(normalize_tracks(mutated)),dump(normalize_tracks(TREE)))

class ActualVoice(unittest.IsolatedAsyncioTestCase):
    async def test_real_transmit_owns_gate_until_cancel_without_extra_writes(self):
        queue=asyncio.Queue();queue.put_nowait(b'one');entered=asyncio.Event();writes=[]
        async def drain():entered.set();await asyncio.Event().wait()
        writer=SimpleNamespace(get_extra_info=lambda key:None,write=writes.append,drain=drain)
        meter=SimpleNamespace(distant_video=set())
        task=asyncio.create_task(env['transmit'](None,writer,queue,meter))
        await asyncio.wait_for(entered.wait(),1);owned=meter.voice_pending
        self.assertIs(owned.writer,writer)
        task.cancel();await asyncio.wait_for(asyncio.gather(task,return_exceptions=True),1)
        self.assertIsNone(meter.voice_pending);self.assertIsNone(owned.writer);self.assertEqual(writes,[b'one'])
    async def test_old_call_cleanup_does_not_detach_new_owned_stream(self):
        meter=SimpleNamespace(distant_video=set());tasks=[];gates=[]
        try:
            for _ in range(2):
                queue=asyncio.Queue();queue.put_nowait(b'x');entered=asyncio.Event()
                async def drain(event=entered):event.set();await asyncio.Event().wait()
                writer=SimpleNamespace(get_extra_info=lambda key:None,write=lambda data:None,drain=drain)
                tasks.append(asyncio.create_task(env['transmit'](None,writer,queue,meter)))
                await asyncio.wait_for(entered.wait(),1);gates.append(meter.voice_pending)
            tasks[0].cancel();await asyncio.gather(tasks[0],return_exceptions=True)
            self.assertIs(meter.voice_pending,gates[1]);self.assertIsNotNone(gates[1].writer)
        finally:
            for task in tasks:task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)


class ActualLoop(unittest.IsolatedAsyncioTestCase):
    async def execute(self,source='camera',queued=8192,action='release',expired=False):
        loop=next(n for n in ast.walk(TREE) if isinstance(n,ast.While) and ast.unparse(n.test)=='at < len(data)')
        body=ast.parse('at=0\nheader=b"head"\nwaited=0.\nnext_write=0.').body+[copy.deepcopy(loop)]
        fn=ast.AsyncFunctionDef(name='actual',args=ast.arguments(posonlyargs=[],args=[],kwonlyargs=[],kw_defaults=[],defaults=[]),body=body,decorator_list=[])
        module=ast.fix_missing_locations(ast.Module(body=[fn],type_ignores=[]))
        events=[];written=[];state={'queue':0,'active':True,'backlog':queued}
        async def sleep(value):
            if value==.02:
                events.append('backlogWait');state['backlog']=0
                if action=='voice':state['queue']=3
                if action=='cancel':raise asyncio.CancelledError()
                if action=='inactive':state['active']=False
            elif value==.01:events.append('voiceWait');state['queue']=0
            else:raise AssertionError(value)
        async def drain():events.append('drain')
        def write(data):events.append('write');written.append(data)
        def sample():
            if source=='screen':raise AssertionError('Screen observed')
            return state['backlog'] > 0
        env={'asyncio':SimpleNamespace(sleep=sleep,wait_for=asyncio.wait_for,TimeoutError=asyncio.TimeoutError),
             'time':time,'data':b'x'*9000,'stamp':1,'flight':[0,0,1],
             'voice_pending_deadline':time.monotonic()+(-1 if expired else 12),
             'desc':{'source':source},'pace':0,'pace_until':0,'qa_camera':None,'active':lambda:state['active'],
             'member':(None,SimpleNamespace(voice_pending=SimpleNamespace(blocked=sample)),SimpleNamespace(qsize=lambda:state['queue'])),
             'queue':SimpleNamespace(),'writer':SimpleNamespace(write=write,drain=drain),
             'self':SimpleNamespace(stages={'voiceWaitMs':0,'pacedMs':0})}
        exec(compile(module,'<actual Tracks.publish chunk loop>','exec'),env)
        try:await env['actual']()
        except BaseException as e:return events,written,e
        return events,written,None
    async def test_ready_fast_camera_and_screen_preserve_exact_framing(self):
        for source in ('camera','screen'):
            e,w,error=await self.execute(source,0)
            self.assertIsNone(error);self.assertEqual(b''.join(w),b'head'+b'x'*9000);self.assertEqual(len(w),3)
            self.assertNotIn('backlogWait',e)
    async def test_after_await_voice_priority_is_rechecked_before_write(self):
        e,w,error=await self.execute(action='voice')
        self.assertIsNone(error);self.assertEqual(e[:3],['backlogWait','voiceWait','write'])
        self.assertEqual(b''.join(w),b'head'+b'x'*9000)
    async def test_cancel_or_consent_change_never_flush_held_bytes(self):
        for action in ('cancel','inactive'):
            e,w,error=await self.execute(action=action)
            self.assertEqual(w,[])
            if action=='cancel':self.assertIsInstance(error,asyncio.CancelledError)
    async def test_busy_frame_has_fixed_deadline(self):
        e,w,error=await self.execute(expired=True)
        self.assertIsInstance(error,asyncio.TimeoutError);self.assertEqual(w,[]);self.assertEqual(e,[])



class ExistingFixtureGuards(unittest.TestCase):

    def test_trace_is_stable_before_media_tasks_and_until_cleanup(self):
        tree = ast.parse((HERE / 'native.py').read_bytes())
        fn = next((n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'case'))
        assignments = [n for n in ast.walk(fn) if isinstance(n, ast.Assign) and any((ast.unparse(t) == 'voice._AUDIO_TRACE' for t in n.targets))]
        self.assertEqual(len(assignments), 2)
        install = next((n for n in assignments if ast.unparse(n.value) == 'Trace()'))
        restore = next((n for n in assignments if ast.unparse(n.value) == 'old_trace'))
        scope = next((n for n in fn.body if isinstance(n, ast.Try)))
        self.assertIs(scope.body[0], install)
        self.assertIs(scope.finalbody[-1], restore)
        self.assertLess(install.lineno, next((n.lineno for n in ast.walk(fn) if isinstance(n, ast.Await) and 'start_server' in ast.unparse(n))))
        self.assertTrue(any(('check_media_tasks(named)' == ast.unparse(n) for n in ast.walk(fn) if isinstance(n, ast.Call))))
        expected = ast.dump(ast.parse('helpers + [t for _, t in named]', mode='eval').body)
        self.assertTrue(any((ast.dump(n) == expected for n in ast.walk(fn))))

    def test_journal_preserves_full_counters_and_bounded_prefix(self):
        tree = ast.parse((HERE / 'native.py').read_bytes())
        node = next((n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'MediaJournal'))
        env = {'time': time}
        exec(compile(ast.Module(body=[node], type_ignores=[]), '<actual journal>', 'exec'), env)
        log = env['MediaJournal']()
        for role in (1, 3, 4, 11, 13, 14):
            for i in range(5000):
                for kind in (1, 2, 3):
                    log.point(kind, role, i, 100, 50)
        report = log.report()
        self.assertEqual(len(log.rows), 2 * 4096 + 4 * 512)
        self.assertEqual(report['totalEvents'], 90000)
        self.assertEqual(report['summarizedEvents'], 90000 - (2 * 4096 + 4 * 512))
        self.assertEqual(report['dropped'], 0)
        self.assertTrue(all((r[2:] == [5000, 500000, 50, 250000] for r in report['rows'])))
        log.point(99, 1)
        self.assertEqual(log.dropped, 1)
        voice = env['MediaJournal']()
        for role in (1, 11):
            for i in range(1101):
                for kind in (1, 2, 3):
                    voice.point(kind, role, i, 100, 50)
        self.assertEqual(voice.report()['summarizedEvents'], 0)

    def test_closed_ssl_readback_uses_original_owned_socket_and_rejects_live_fd(self):
        source = ast.parse((HERE / 'native.py').read_bytes())
        fn = next((n for n in source.body if isinstance(n, ast.FunctionDef) and n.name == 'owned_sockets_closed'))
        env = {}
        exec(compile(ast.Module(body=[fn], type_ignores=[]), '<actual cleanup readback>', 'exec'), env)
        closed = SimpleNamespace(get_extra_info=lambda key: None)
        with self.assertRaises(AttributeError):
            closed.get_extra_info('socket').fileno()
        check = env['owned_sockets_closed']
        self.assertTrue(check([closed], [SimpleNamespace(fileno=lambda: -1)]))
        self.assertFalse(check([closed], [SimpleNamespace(fileno=lambda: 14)]))
        self.assertFalse(check([closed], []))
        self.assertFalse(check([closed], [None]))
        text = ast.unparse(source)
        self.assertEqual(text.count("raw_sockets.append(writer.get_extra_info('socket'))"), 2)

class ActualAudioObservation(unittest.IsolatedAsyncioTestCase):
    def actual_reader(self):
        path=HERE/'voice_transport_candidate.py'
        source=path.read_bytes()
        self.assertTrue(source)
        fn=next(n for n in ast.parse(source).body if isinstance(n,ast.AsyncFunctionDef) and n.name=='read_audio_packet')
        env={'asyncio':asyncio,'time':time,'struct':struct,'MAX_PACKET':1275,'VoiceError':ValueError,'_AUDIO_TRACE':None}
        exec(compile(ast.Module(body=[fn],type_ignores=[]),'<exact86d5 read_audio_packet>','exec'),env)
        return env
    async def probe(self,change_during_read):
        env=self.actual_reader();entered=asyncio.Event();stream=asyncio.StreamReader()
        class Reader:
            async def readexactly(self,n):entered.set();return await stream.readexactly(n)
        trace=SimpleNamespace(flow=lambda value:1,point=lambda *a,**k:None)
        if not change_during_read:env['_AUDIO_TRACE']=trace
        task=asyncio.create_task(env['read_audio_packet'](Reader()))
        await asyncio.wait_for(entered.wait(),1)
        env['_AUDIO_TRACE']=trace;stream.feed_data(b'\x00\x01X')
        return await asyncio.wait_for(task,1)
    async def test_old_mid_read_enable_reproduces_first_header_failure(self):
        with self.assertRaises(UnboundLocalError):await self.probe(True)
    async def test_stable_trace_before_task_delivers_payload(self):
        self.assertEqual(await self.probe(False),b'X')
    async def test_monitor_does_not_hide_receive_exception(self):
        tree=ast.parse((HERE/'native.py').read_bytes())
        nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in ('check_media_tasks','media_task_failures')]
        env={};exec(compile(ast.Module(body=nodes,type_ignores=[]),'<actual monitor>','exec'),env)
        async def broken():raise UnboundLocalError('private detail must not be copied')
        task=asyncio.create_task(broken())
        with self.assertRaises(UnboundLocalError):await task
        with self.assertRaises(UnboundLocalError):env['check_media_tasks']([(20,task)])
        rows=env['media_task_failures']([(20,task)])
        self.assertEqual(rows[0]['role'],20);self.assertEqual(rows[0]['errorType'],'UnboundLocalError')
        self.assertEqual(set(rows[0]),{'role','errorType','sourceLine'})



if __name__=="__main__":unittest.main(verbosity=2)
