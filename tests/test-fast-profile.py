"""Trust boundaries, failover and pre-call measurements. No network access."""
import asyncio
from pathlib import Path
import runpy
import sys
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch

linux = Path(__file__).resolve().parents[1]/"browser/tor-browser/linux"
with patch.dict(sys.modules, {"fcntl":NS()} if sys.platform=="win32" else {}):
    air = runpy.run_path(str(linux/"contact_air.py"))
api = runpy.run_path(str(linux/"invite_transport.py"))
join = runpy.run_path(str(linux/"join_link.py"))
one = "tls://1.1.1.1:17907?key="+"1"*64
two = "tls://9.9.9.9:17907?key="+"2"*64
near = two.replace("9.9.9.9", "1.1.1.2")
onion = "onion://"+api["onion_host"](bytes(32))+":17907?key="+"3"*64


def path(uri, latency=50, rate=2000):
    p = api["DirectPath"](uri)
    p.online, p.rtt, p.rate = True, latency, rate
    p.sample, p.worker.close = AsyncMock(), AsyncMock()
    async def attach():
        p.attached = True
        return True
    p.attach = AsyncMock(side_effect=attach)
    return p


class Routes(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.pool = api["FastPool"]([one,two])
        self.a, self.b = path(one), path(two)
        self.pool.paths = {one:self.a, two:self.b}

    def test_operator_exception_is_not_an_invitation(self):
        private = one.replace("1.1.1.1","10.3.8.5")
        self.assertEqual(api["peer"](private,operator=True),private)
        for uri in (private, private.split("?")[0], one.replace("tls","tcp"), one.replace("1.1.1.1","example.org")):
            with self.assertRaises(ValueError):
                api["peer"](uri)
        with self.assertRaises(ValueError):
            api["peer"](one.replace("1.1.1.1","127.0.0.1"),operator=True)

    def test_admin_requires_key_and_address(self):
        w = api["Transport"]()
        row = dict(key=one.split("=")[1],remote=one.split("?")[0])
        self.assertIs(w.match([row],one),row)
        self.assertIsNone(w.match([{**row,"key":"0"*64}],one))
        self.assertIsNone(w.match([{**row,"remote":two}],one))

    async def test_local_joiner_needs_three_bindings(self):
        w = api["Transport"]()
        w.config = {}
        w.stage_local_link()
        self.assertEqual(w.config["AllowedPublicKeys"],[w.link_credential["PublicKey"]])
        self.assertTrue(w.link_endpoint.startswith("tls://127.0.0.1:"))
        bridge = w.linker = api["Transport"]()
        w.local = bridge.local = "tls://127.0.0.1:17910?key="+"9"*64
        ends = [dict(key=u.split("=")[1],remote=u.split("?")[0]) for u in (w.local,w.link_endpoint)]
        bridge.peers = AsyncMock(return_value=ends)
        row = dict(key=w.link_credential["PublicKey"],remote="tls://127.0.0.1:50000")
        self.assertTrue(await w.linked([row]))
        self.assertFalse(await w.linked([dict(row,key="1"*64)]))
        self.assertFalse(await w.linked([dict(row,remote="tls://1.1.1.1:50000")]))
        ends[0]["key"]="0"*64
        self.assertFalse(await w.linked([row]))
        ends.pop(0)
        self.assertFalse(await w.linked([row]))
        await w.close()
        self.assertIsNone(w.link_credential)
        self.assertIsNone(w.linker)

    async def test_switch_timestamp_only_for_busy_failed_path(self):
        await self.pool.step()
        self.assertEqual(self.pool.returned_at,0)
        self.pool.busy = True
        self.a.attached = self.a.online = False
        self.a.failures = 2
        await self.pool.step()
        self.assertIs(self.pool.active,self.b)
        self.assertGreater(self.pool.returned_at,0)

    async def test_only_invitation_peer_uses_one_connection_and_both_pins(self):
        pool = api["FastPool"]([one])
        worker = api["Transport"]()
        worker.local = two
        rows = [dict(key=one.split("=")[1],remote=one.split("?")[0])]
        worker.update, worker.peers, worker.close = AsyncMock(), AsyncMock(return_value=rows), AsyncMock()
        with patch.dict(api["DirectPath"].__init__.__globals__, {
                "Transport":lambda:worker, "socket_metrics":AsyncMock(return_value=None)}):
            await pool.step()
            self.assertFalse(pool.report()["ready"])
            # Медленная привязка одного пира не должна терять уже
            # установленный внешний сеанс на 12-й секунде.
            pool.paths[one].started-=16
            await pool.step()
            self.assertIs(pool.paths[one].worker,worker)
            worker.close.assert_not_awaited()
            rows.append(dict(key=two.split("=")[1], remote=two.split("?")[0]))
            await pool.step()
            self.assertTrue(pool.report()["ready"])
            self.assertIs(pool.active.worker,worker)
            worker.update.assert_awaited_once_with([one],managed=True)
            await pool.replace([two])
            self.assertIsNone(pool.active)
            worker.close.assert_awaited_once()

    async def test_warming_backup_does_not_get_dropped_before_handshake(self):
        self.b.online=False
        self.b.failures=9
        self.b.started-=14
        await self.pool.step()
        self.assertIs(self.pool.active,self.a)
        self.b.worker.close.assert_not_awaited()
        self.assertFalse(self.pool.report()["backup"])
        self.b.started-=20
        await self.pool.step()
        self.b.worker.close.assert_awaited_once()
        self.assertIs(self.pool.active,self.a)

    async def test_slow_standby_recheck_and_revocation(self):
        for revoke in (False,True):
            candidate = api["DirectPath"](one)
            previous = candidate.worker
            previous.close = AsyncMock()
            linked = api["Transport"]()
            linked.local, linked.update, linked.close = two, AsyncMock(), AsyncMock()
            async def peers():
                if linked.peers.await_count<=30:
                    return []
                candidate.cancel_link = revoke
                return [dict(key=u.split("=")[1],remote=u.split("?")[0]) for u in (one,two)]
            linked.peers = AsyncMock(side_effect=peers)
            with patch.dict(candidate.attach.__globals__, {"Transport":lambda:linked}), patch.object(asyncio,"sleep",AsyncMock()):
                self.assertEqual(await candidate.attach(),not revoke)
            self.assertIs(candidate.worker,previous if revoke else linked)
            (linked if revoke else previous).close.assert_awaited_once()
            candidate.worker.close.assert_not_awaited()

    async def test_no_automatic_fallback_between_families(self):
        routes = api["CallRoutes"]()
        with self.assertRaises(ValueError):
            await routes.update([one,onion])
        self.assertIsNone(routes.fast)
        links = join["Links"].__new__(join["Links"])
        links.operator, links.next_discovery = [two], float("inf")
        self.assertEqual(links.direct_entries([one]), [one,two])
        self.assertEqual(links.direct_entries([onion]), [onion])
        links.lobby, links.mail = NS(room=None), NS(get=lambda key,_:{"entries":[onion]} if key==join["CACHE"] else None)
        links.saved, links.transport, links.next_restore = (), NS(update=AsyncMock()), 0
        await links.restore_transport()
        links.transport.update.assert_awaited_once_with([])

    async def test_fastest_with_budget_then_low_latency(self):
        self.a.rtt, self.a.rate = 1, 150
        self.b.rtt, self.b.rate = 50, 3700
        await self.pool.step()
        self.assertIs(self.pool.active,self.b)
        self.assertTrue(self.pool.report()["backup"])
        self.assertNotIn(one, str(self.pool.report()))
        self.a.rate, self.pool.switched = 3700, 0
        self.pool.busy = True
        for _ in range(6):
            await self.pool.step()
        self.assertIs(self.pool.active,self.b)
        self.pool.busy = False
        for _ in range(4):
            await self.pool.step()
        self.assertIs(self.pool.active,self.a)

    async def test_single_lost_sample_is_not_failure(self):
        await self.pool.step()
        self.pool.busy = True
        self.a.online = self.a.attached = False
        self.a.failures = 1
        await self.pool.step()
        self.assertIs(self.pool.active,self.a)
        self.a.failures = 2
        await self.pool.step()
        self.assertIs(self.pool.active,self.b)
        self.a.worker.close.assert_awaited_once()
        self.assertNotIn(one,self.pool.paths)

    async def test_reject_same_key_and_show_shared_subnet(self):
        self.assertFalse(api["separate"](one,two.replace("2"*64,"1"*64)))
        self.b.uri=near
        await self.pool.step()
        self.assertTrue(self.pool.report()["shared"])
        self.assertFalse(self.pool.report()["backup"])

    def test_idle_traffic_never_claims_bandwidth(self):
        self.a.rate = None
        self.a.observe({"bytes_recvd":1024},1)
        self.a.observe({"bytes_recvd":1040},2)
        self.assertIsNone(self.a.rate)
        self.a.observe({"bytes_recvd":101040},3)
        self.assertEqual(self.a.rate,800)
        self.a.observe({"bytes_recvd":101042},60)
        self.assertIsNone(self.a.rate)


class Survey(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.pool = NS(generation=1)
        self.lobby = NS(room=None,me={"id":"self"},known={"a":({"id":"a"},b""),"b":({"id":"b"},b"")},
                        live=NS(active=False),route_current=lambda:True,
                        links=NS(transport=NS(fast=self.pool,current=NS(onion=None))))
        self.s = self.lobby.survey = air["FastSurvey"](self.lobby)
        self.modes = air["track_module"]["spatial_modes"]("720p30")

    def record(self, who="a", speed=6000, rtt=40):
        self.s.results[who]=(time.monotonic(),self.s.route(),dict(rtt=rtt,up=speed,down=speed))

    def test_route_change_and_expired_hint(self):
        self.record()
        self.assertEqual(self.s.estimate(["a"],self.modes)["level"],0)
        self.pool.generation+=1
        self.assertIsNone(self.s.recent("a"))
        self.record()
        with patch.object(time,"monotonic",return_value=time.monotonic()+61):
            self.assertIsNone(self.s.recent("a"))

    async def test_only_selected_verified_people_and_only_once(self):
        self.s.measure=AsyncMock(return_value=dict(up=2000,down=5000,rtt=60))
        await self.s.select(["unknown","a","a"])
        await self.s.job
        await self.s.select(["a"])
        self.s.measure.assert_awaited_once_with("a")
        await self.s.select([])
        self.assertIsNone(self.s.report())
        with self.assertRaises(ValueError):
            await self.s.select(["a"]*8)

    async def test_no_probe_over_tor_during_call_or_after_lock(self):
        for attr,key,val in [(self.lobby.links.transport.current,"onion",True),(self.lobby,"room","r"),
                             (self.lobby.live,"active",True),(self.lobby,"me",None)]:
            old=getattr(attr,key)
            setattr(attr,key,val)
            await self.s.select(["a"])
            self.assertIsNone(self.s.job)
            setattr(attr,key,old)

    async def test_limits_and_group_budget(self):
        self.s.limit("a",self.s.sent)
        for who in ("a","unknown"):
            with self.assertRaises(ValueError):
                self.s.limit(who,self.s.sent)
        self.record(speed=3000)
        self.record("b",speed=3000)
        self.assertEqual(self.s.estimate(["a"],self.modes)["level"],0)
        self.assertEqual(self.s.estimate(["a","b"],self.modes)["level"],1)
        self.record(rtt=530)
        self.assertEqual(self.s.estimate(["a"],self.modes)["reason"],"latency")

    async def test_actual_track_starts_with_selected_level_then_recovers(self):
        self.record(speed=400)
        self.lobby.room="r"
        self.lobby.session=NS(phase="connected")
        self.lobby.roster=[self.lobby.me,dict(id="a")]
        self.lobby.video=NS(capture=None,resume=False,connection=lambda _:True)
        tracks=air["track_module"]["Tracks"](self.lobby,None)
        tracks.send=AsyncMock()
        key=tracks.start("camera","720p30",version=3)
        self.assertEqual(tracks.status(key)["level"],2)
        self.assertEqual(tracks.quality.observe(False,time.monotonic()+7),1)
        self.assertEqual(tracks.quality.observe(False,time.monotonic()+14),0)
        tracks.stop()
        await asyncio.gather(*tracks.jobs,return_exceptions=True)

    async def test_first_activation_does_not_invalidate_the_first_measurement(self):
        self.pool.generation = 0
        async def warming(delay):
            if delay==.1:
                self.pool.generation=1
        async def measure(who):
            self.assertEqual(self.pool.generation,1)
            return dict(up=4000,down=5000,rtt=25)
        self.s.measure=measure
        with patch.object(asyncio, "sleep", warming):
            await self.s.select(["a"])
            await self.s.job
        self.assertEqual(self.s.report()["checked"],1)
        self.assertEqual(self.s.report()["level"],0)

    async def test_cold_listener_retries_once_only_before_probe(self):
        self.s.allowance=AsyncMock(return_value=(None,32768))
        self.lobby.signal_stream=AsyncMock(side_effect=ConnectionRefusedError)
        with patch.object(asyncio, "sleep", AsyncMock()):
            with self.assertRaises(ConnectionRefusedError):
                await self.s.measure("a")
        self.assertEqual(self.lobby.signal_stream.await_count,2)
        with self.assertRaises(ValueError):
            await self.s.measure("a")
        self.lobby.signal_stream=AsyncMock(side_effect=ValueError)
        with self.assertRaises(ValueError):
            await self.s.measure("b")
        self.lobby.signal_stream.assert_awaited_once()

    async def test_schedule_and_energy_block_before_dial(self):
        self.lobby.signal_stream=AsyncMock()
        guard=NS(ready=True,low=True)
        window=NS(probe=AsyncMock(),allows=lambda *a:True,resources=guard,require_budget=AsyncMock())
        self.lobby.sync=NS(copies=NS(window=window))
        with self.assertRaises(ValueError):
            await self.s.measure("a")
        self.lobby.signal_stream.assert_not_called()


if __name__=="__main__":
    unittest.main()
