"""Actual sender-loop branch guards; no network, codec or VM execution."""
import ast
import asyncio
import copy
from pathlib import Path
import socket
import struct
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
TREE=ast.parse((HERE/'air_tracks_candidate.py').read_bytes())
HELPER=next(n for n in TREE.body if isinstance(n,ast.FunctionDef) and n.name=='camera_unsent')
ns={};exec(compile(ast.Module(body=[HELPER],type_ignores=[]),'<actual camera_unsent>','exec'),{'struct':struct},ns)
backlog=ns['camera_unsent']


def normalize(tree):
    tree=copy.deepcopy(tree)
    tree.body=[n for n in tree.body if not(isinstance(n,ast.FunctionDef) and n.name=='camera_unsent')]
    exact=('camera_deadline = time.monotonic() + 12.', '''if desc["source"] == "camera":
    backlog = camera_unsent(writer)
    if backlog is not None and backlog > 4096:
        if time.monotonic() >= camera_deadline:
            raise asyncio.TimeoutError()
        await asyncio.sleep(.005)
        continue''')
    keys={ast.dump(ast.parse(s).body[0]) for s in exact}
    class Strip(ast.NodeTransformer):
        def generic_visit(self,node):
            if isinstance(node,ast.stmt) and ast.dump(node) in keys:return None
            return super().generic_visit(node)
    return Strip().visit(tree)


def writer():
    raw=bytearray(232);struct.pack_into('=I',raw,144,100)
    sock=SimpleNamespace(getsockopt=lambda *a:bytes(raw))
    inner=SimpleNamespace(get_extra_info=lambda k:sock,get_write_buffer_size=lambda:400)
    proto=SimpleNamespace(_transport=inner,_write_buffer_size=200,_sslpipe=SimpleNamespace(_outgoing=SimpleNamespace(pending=300)))
    return SimpleNamespace(get_extra_info=lambda k:sock,transport=SimpleNamespace(_ssl_protocol=proto,get_write_buffer_size=lambda:999999))


class Pure(unittest.TestCase):
    def test_closed_ssl_readback_uses_original_owned_socket_and_rejects_live_fd(self):
        source=ast.parse((HERE/'native.py').read_bytes())
        fn=next(n for n in source.body if isinstance(n,ast.FunctionDef) and n.name=='owned_sockets_closed')
        env={};exec(compile(ast.Module(body=[fn],type_ignores=[]),'<actual cleanup readback>','exec'),env)
        closed=SimpleNamespace(get_extra_info=lambda key:None)
        with self.assertRaises(AttributeError):closed.get_extra_info('socket').fileno()
        check=env['owned_sockets_closed']
        self.assertTrue(check([closed],[SimpleNamespace(fileno=lambda:-1)]))
        self.assertFalse(check([closed],[SimpleNamespace(fileno=lambda:14)]))
        self.assertFalse(check([closed],[]));self.assertFalse(check([closed],[None]))
        # Ownership is captured at both real writer acquisition sites.
        text=ast.unparse(source)
        self.assertEqual(text.count("raw_sockets.append(writer.get_extra_info('socket'))"),2)
    def test_buffers_do_not_count_public_ssl_alias(self):
        with patch.object(socket,'TCP_INFO',11,create=True):self.assertEqual(backlog(writer()),1000)
    def test_unavailable_or_foreign_stream_keeps_original_path(self):
        w=writer();w.transport._ssl_protocol._transport.get_extra_info=lambda k:object()
        self.assertIsNone(backlog(w))
        w=writer();w.transport._ssl_protocol._write_buffer_size=-1
        with patch.object(socket,'TCP_INFO',11,create=True):self.assertIsNone(backlog(w))
    def test_normalizer_does_not_remove_other_scheduling_mutation(self):
        clean=normalize(TREE);bad=copy.deepcopy(TREE)
        node=next(n for n in ast.walk(bad) if isinstance(n,ast.Constant) and n.value==.01)
        node.value=.011
        self.assertNotEqual(ast.dump(normalize(bad)),ast.dump(clean))


class ActualLoop(unittest.IsolatedAsyncioTestCase):
    async def execute(self,source='camera',queued=8192,action='release',expired=False):
        loop=next(n for n in ast.walk(TREE) if isinstance(n,ast.While) and ast.unparse(n.test)=='at < len(data)')
        body=ast.parse('at=0\nheader=b"head"\nwaited=0.\nnext_write=0.').body+[copy.deepcopy(loop)]
        fn=ast.AsyncFunctionDef(name='actual',args=ast.arguments(posonlyargs=[],args=[],kwonlyargs=[],kw_defaults=[],defaults=[]),body=body,decorator_list=[])
        module=ast.fix_missing_locations(ast.Module(body=[fn],type_ignores=[]))
        events=[];written=[];state={'queue':0,'active':True,'backlog':queued}
        async def sleep(value):
            if value==.005:
                events.append('backlogWait');state['backlog']=0
                if action=='voice':state['queue']=3
                if action=='cancel':raise asyncio.CancelledError()
                if action=='inactive':state['active']=False
            elif value==.01:events.append('voiceWait');state['queue']=0
            else:raise AssertionError(value)
        async def drain():events.append('drain')
        def write(data):events.append('write');written.append(data)
        def sample(w):
            if source=='screen':raise AssertionError('Screen observed')
            return state['backlog']
        env={'asyncio':SimpleNamespace(sleep=sleep,wait_for=asyncio.wait_for,TimeoutError=asyncio.TimeoutError),
             'time':time,'data':b'x'*9000,'stamp':1,'flight':[0,0,1],
             'camera_deadline':time.monotonic()+(-1 if expired else 12),
             'desc':{'source':source},'pace':0,'pace_until':0,'qa_camera':None,'active':lambda:state['active'],
             'member':(None,None,SimpleNamespace(qsize=lambda:state['queue'])),
             'queue':SimpleNamespace(),'writer':SimpleNamespace(write=write,drain=drain),
             'self':SimpleNamespace(stages={'voiceWaitMs':0,'pacedMs':0}),'camera_unsent':sample}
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


if __name__=='__main__':unittest.main()
