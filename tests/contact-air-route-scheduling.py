#!/usr/bin/env python3
"""Проверка фактического Lobby без сети, TLS-файлов и системных процессов.

Управляемая блокировка identity освобождается задачей того же цикла событий:
старый синхронный путь не позволяет ей выполниться. Таймаут — только защита
от зависания отрицательного контроля, не допустимая задержка аудиоканала.
"""
import argparse
import ast
import asyncio
from contextlib import suppress
import inspect
from pathlib import Path
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

ROOT=Path(__file__).resolve().parents[1]
DEFAULT=ROOT/'browser/tor-browser/linux/contact_air.py'
SOURCE=DEFAULT


def load_lobby():
    tree=ast.parse(SOURCE.read_text(encoding='utf-8'))
    node=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='Lobby')
    scope={'asyncio':asyncio,'time':time,'suppress':suppress}
    exec(compile(ast.Module(body=[node],type_ignores=[]),str(SOURCE),'exec'),scope)
    return scope['Lobby'],scope,tree


class Pair:
    def __init__(self):self.stamp=17
    def __truediv__(self,name):
        assert name=='cert'
        return SimpleNamespace(stat=lambda:SimpleNamespace(st_mtime_ns=self.stamp))


class RouteSchedulingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        cls,self.scope,self.tree=load_lobby()
        self.lobby=cls.__new__(cls)
        self.lobby.endpoint={'address':'200::1','device':'a'*64,'certificate':'fixture'}
        self.lobby.device='a'*64
        self.lobby.interface='fixture0'
        self.lobby.pair=Pair()
        self.lobby.check_route_at=0.
        self.lobby.watch_route=None
        self.lobby.next_cert_check=0.
        self.lobby.cert_stamp=11
        self.lobby.route_check_job=None
        self.lobby.route_check_epoch=0
        self.lobby.route_check_closed=False
        self.result=(self.lobby.pair,self.lobby.interface,self.lobby.endpoint.copy())
        self.scope['identity']=lambda device:self.result
        self.releases=[]

    def tearDown(self):
        for release in self.releases:release.set()

    async def invoke(self):
        # Поддерживает отрицательный контроль с исходным синхронным методом.
        result=self.lobby.route_current()
        return await result if inspect.isawaitable(result) else result

    def gated_identity(self):
        loop=asyncio.get_running_loop()
        entered=asyncio.Event()
        release=threading.Event()
        self.releases.append(release)
        evidence={'calls':0,'releasedByAsync':False,'thread':None}
        def identity(device):
            evidence['calls']+=1
            evidence['thread']=threading.get_ident()
            loop.call_soon_threadsafe(entered.set)
            evidence['releasedByAsync']=release.wait(2)
            return self.result
        self.scope['identity']=identity
        return entered,release,evidence

    async def test_blocked_system_probe_does_not_block_audio_event_loop(self):
        entered,release,evidence=self.gated_identity()
        progressed=asyncio.Event()
        async def audio_pump():
            await entered.wait()
            progressed.set()
            release.set()
        pump=asyncio.create_task(audio_pump())
        try:
            self.assertTrue(await self.invoke())
            await asyncio.wait_for(pump,3)
            self.assertTrue(progressed.is_set())
            self.assertTrue(evidence['releasedByAsync'], 'System probe blocked the audio event loop')
            self.assertNotEqual(evidence['thread'],threading.get_ident())
            self.assertEqual(self.lobby.cert_stamp,17)
        finally:
            release.set();pump.cancel()
            await asyncio.gather(pump,return_exceptions=True)

    async def test_singleflight_survives_cancelled_waiter(self):
        entered,release,evidence=self.gated_identity()
        first=asyncio.create_task(self.invoke())
        await asyncio.wait_for(entered.wait(),3)
        second_entered=asyncio.Event()
        async def second_call():
            second_entered.set()
            return await self.invoke()
        second=asyncio.create_task(second_call())
        await second_entered.wait()
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):await first
        self.assertEqual(self.lobby.cert_stamp,11)
        self.assertIsNotNone(self.lobby.route_check_job)
        self.assertFalse(self.lobby.route_check_job[0].done())
        third=asyncio.create_task(self.invoke())
        release.set()
        self.assertEqual(await asyncio.gather(second,third),[True,True])
        self.assertEqual(evidence['calls'],1)
        self.assertIsNone(self.lobby.route_check_job)

    async def test_cancelled_only_waiter_does_not_apply_late_result(self):
        entered,release,evidence=self.gated_identity()
        first=asyncio.create_task(self.invoke())
        await asyncio.wait_for(entered.wait(),3)
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):await first
        pending=self.lobby.route_check_job[0]
        release.set()
        await asyncio.wait_for(asyncio.shield(pending),3)
        self.assertEqual(self.lobby.cert_stamp,11)
        self.assertEqual(self.lobby.next_cert_check,0)
        # Следующий действующий вызов принимает тот же результат, не новый subprocess.
        self.assertTrue(await self.invoke())
        self.assertEqual(evidence['calls'],1)
        self.assertEqual(self.lobby.cert_stamp,17)

    async def test_shutdown_revokes_result_and_drains_one_owned_probe(self):
        entered,release,evidence=self.gated_identity()
        first=asyncio.create_task(self.invoke())
        await asyncio.wait_for(entered.wait(),3)
        ended=asyncio.Event()
        self.lobby.bridge_lease_job=None
        self.lobby.links=self.lobby.sync=self.lobby.server=None
        self.lobby.guests=set()
        self.lobby.pending={'fixture':True}
        self.lobby.known={'fixture':True}
        self.lobby.me={'fixture':True}
        async def end():ended.set()
        self.lobby.end=AsyncMock(side_effect=end)
        shutting=asyncio.create_task(self.lobby.shutdown())
        await asyncio.wait_for(ended.wait(),3)
        self.assertTrue(self.lobby.route_check_closed)
        self.assertFalse(await self.invoke())
        self.assertFalse(shutting.done())
        release.set()
        self.assertFalse(await first)
        await asyncio.wait_for(shutting,3)
        self.assertEqual(self.lobby.cert_stamp,11)
        self.assertEqual(self.lobby.next_cert_check,0)
        self.assertIsNone(self.lobby.route_check_job)
        self.assertEqual(evidence['calls'],1)
        self.assertEqual(self.lobby.pending,{})
        self.assertIsNone(self.lobby.me)

    async def test_changed_route_still_rejected(self):
        for changed in [('other0',self.result[2]),('fixture0',{**self.result[2],'address':'200::2'}),
                        ('fixture0',{**self.result[2],'certificate':'changed'})]:
            self.lobby.check_route_at=0
            self.scope['identity']=lambda device:(self.lobby.pair,*changed)
            self.assertFalse(await self.invoke())

    async def test_probe_exception_does_not_update_certificate_cache(self):
        def failed(device):raise OSError('fixture')
        self.scope['identity']=failed
        with self.assertRaises(OSError):await self.invoke()
        self.assertEqual(self.lobby.cert_stamp,11)
        self.assertEqual(self.lobby.next_cert_check,0)
        self.assertIsNone(self.lobby.route_check_job)

    async def test_cache_hit_and_empty_netlink_do_not_launch_probe(self):
        def forbidden(device):raise AssertionError('Unexpected identity probe')
        self.scope['identity']=forbidden
        self.lobby.check_route_at=time.monotonic()+10
        self.assertTrue(await self.invoke())
        self.lobby.check_route_at=0
        self.lobby.next_cert_check=time.monotonic()+86400
        self.lobby.cert_stamp=17
        def no_events(size):raise BlockingIOError
        self.lobby.watch_route=SimpleNamespace(recv=no_events)
        self.assertTrue(await self.invoke())

    async def test_epoch_reconfiguration_rejects_stale_result(self):
        entered,release,evidence=self.gated_identity()
        first=asyncio.create_task(self.invoke())
        await asyncio.wait_for(entered.wait(),3)
        self.lobby.route_check_epoch+=1
        self.lobby.route_check_closed=False
        release.set()
        self.assertFalse(await first)
        self.assertEqual(self.lobby.cert_stamp,11)
        self.assertEqual(self.lobby.next_cert_check,0)

    def test_all_actual_route_current_callers_await(self):
        parents={id(child):node for node in ast.walk(self.tree) for child in ast.iter_child_nodes(node)}
        calls=[n for n in ast.walk(self.tree) if isinstance(n,ast.Call)
               and isinstance(n.func,ast.Attribute) and n.func.attr=='route_current']
        self.assertEqual(len(calls),3)
        self.assertTrue(all(isinstance(parents[id(n)],ast.Await) for n in calls))
        cls=next(n for n in self.tree.body if isinstance(n,ast.ClassDef) and n.name=='Lobby')
        method=next(n for n in cls.body if n.name=='route_current')
        self.assertIsInstance(method,ast.AsyncFunctionDef)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--source',type=Path,default=DEFAULT)
    args,remaining=parser.parse_known_args()
    SOURCE=args.source
    unittest.main(argv=[__file__,*remaining])
