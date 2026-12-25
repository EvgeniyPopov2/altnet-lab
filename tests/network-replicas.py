"""Публичные реплики, резерв, сбой тома и конкурентная запись."""
import base64
import concurrent.futures
import hashlib
import itertools
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root/"scripts"),str(root/"browser/tor-browser/linux")]
import network_store as store
import replica_car as codec


def fixture(payload):
    raw=b"\x01\x55\x12\x20"+hashlib.sha256(payload).digest()
    cid="b"+base64.b32encode(raw).decode().lower().rstrip("=")
    h=b"\xa2\x65roots\x81\xd8\x2a\x58\x25\x00"+raw+b"\x67version\x01"
    size=len(raw)+len(payload)
    prefix=bytearray()
    while size>=128:
        prefix.append(128+(size&127))
        size>>=7
    prefix.append(size)
    return cid, bytes([len(h)])+h+prefix+raw+payload


class ResourceLimits(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        ctx=patch.object(store,"STATE",self.root/"policy")
        ctx.start();self.addCleanup(ctx.stop)
        self.window=store.TransferWindow("a"*64)
        self.guard=self.window.resources

    def test_cpu_averages_and_reset(self):
        sample=self.root/"stat"
        sample.write_text("cpu  10 5 5 70 3 2 3 2 7 3\n")
        self.assertEqual(store.cpu_ticks(sample),(100,73))
        guard=self.guard
        for ticks,cap,hold in [((100,73),0,False),((200,76),0,False),((300,79),1024,True),
                               ((400,108),1024,False),((500,169),1024,False),((600,225),0,False),
                               ((1,1),0,False)]:
            guard.update(ticks,None,None,8000)
            self.assertEqual(guard.report()["limit"],cap)
            self.assertEqual(self.window.allows(),not hold)
            self.assertEqual(self.window.allows(True),not hold)

    def test_battery_removal_multiple_batteries_and_thresholds(self):
        self.assertEqual(store.battery_state(self.root),(None,None))
        for name,capacity,scope in [("BAT0",64,"System"),("BAT1",23,"System"),("mouse",1,"Device")]:
            device=self.root/name
            device.mkdir()
            for field,value in dict(type="Battery",status="Discharging",scope=scope,capacity=str(capacity)).items():
                (device/field).write_text(value)
        self.assertEqual(store.battery_state(self.root),(23,True))
        for pct,power,limit,hold in [(25,True,512,False),(29,True,512,False),(10,True,512,True),
                                    (13,True,512,True),(16,True,512,False),(8,False,0,False),(None,None,0,False)]:
            self.guard.update(None,pct,power,2000)
            self.assertEqual(self.guard.report()["limit"],limit)
            self.assertEqual(self.window.allows(True),not hold)
        (self.root/"BAT0"/"status").write_text("Full")
        (self.root/"BAT1"/"status").write_text("Charging")
        self.assertEqual(store.battery_state(self.root),(23,False))

    def test_low_disk_does_not_stop_uploads(self):
        for free,limit,full in [(254,512,False),(96,512,True),(149,512,True),(165,512,False),(380,512,False),(410,0,False)]:
            self.guard.update(None,None,None,free)
            self.assertEqual(self.guard.report()["limit"],limit)
            self.assertEqual(self.window.allows(),not full)
            self.assertTrue(self.window.allows(True))

    async def test_disk_reserve_measured_on_profile_store(self):
        path=self.root/"copies"
        path.mkdir()
        stat=os.statvfs(path)
        store.configure(str(path),100*store.MIB,stat.f_bavail*stat.f_frsize)
        self.assertTrue(await self.window.probe())
        self.assertFalse(await self.window.probe())
        self.assertTrue(self.guard.report()["full"])
        self.assertFalse(self.window.allows())
        self.assertTrue(self.window.allows(True))
        self.assertFalse(store.TransferWindow("b"*64,anonymous=True).resources.report()["full"])

    def test_link_deterioration_recovery_expiry_and_no_peer_identifiers(self):
        g=self.guard
        with patch.object(store.time,"monotonic",return_value=8):
            g.observe(32768,.3)
            self.assertEqual(g.report()["link"],"unknown")
            g.observe(32768,.25)
            self.assertEqual(g.report()["limit"],256)
            for _ in range(16):g.observe(32768,.01)
            self.assertEqual(g.report()["link"],"stable")
            g.observe(0,0,True)
            self.assertEqual(g.report()["flags"],["link"])
        with patch.object(store.time,"monotonic",return_value=54):
            self.assertEqual(g.report()["limit"],0)
            self.assertEqual(g.report()["link"],"unknown")
        self.assertEqual(set(g.report()),{"cpu","battery","draining","free","link","flags","limit","hold","full","ram","available","temp","cores","weak","budget"})

    def test_nested_cgroup_memory_and_unlimited_child(self):
        tree=self.root/"cgroup"
        group=tree/"slice"/"service"
        group.mkdir(parents=True)
        member=self.root/"self"
        member.write_text("0::/slice/service\n")
        def limits(path,used,maximum,high):
            for name,value in (("current",used),("max",maximum),("high",high)):
                (path/("memory."+name)).write_text(str(value*store.MIB if isinstance(value,int) else value)+"\n")
        def read():return store.cgroup_memory(4096,2500,member,tree)
        limits(group,50,"max","max")
        self.assertEqual(read(),(4096,2500))
        limits(group.parent,1900,2048,"max")
        self.assertEqual(read(),(2048,148))
        limits(group,450,1024,512)
        self.assertEqual(read(),(512,62))
        self.assertEqual(store.cgroup_memory(4096,10,member,tree),(512,10))
        limits(group,530,1024,512)
        self.assertEqual(read(),(512,0))
        (group/"memory.current").unlink()
        self.assertEqual(read(),(2048,148))
        member.write_text("0::/../other\n")
        self.assertEqual(read(),(4096,2500))
        member.write_text("2:cpu:/other\n")
        self.assertEqual(read(),(4096,2500))

    def test_small_cgroup_resumes_without_ignoring_full_disk(self):
        for total,low,recover in [(256,80,220),(512,144,480),(4096,180,1200)]:
            self.guard.metrics(total,low,None,2)
            self.assertFalse(self.window.allows())
            self.assertFalse(self.window.allows(True))
            self.guard.update(None,None,None,0,(total,recover,None,2))
            self.assertFalse(self.window.allows())
            self.assertTrue(self.window.allows(True))
            self.guard.update(None,None,None,1024)
            self.assertTrue(self.window.allows())

    def test_combined_pressure_only_reopens_a_direction_when_all_its_guards_clear(self):
        for ticks,available,free,cpu,download,upload in [
                ((100,70),480,900,False,True,True),
                ((200,71),140,0,False,False,False),
                ((300,72),140,0,True,False,False),
                ((400,82),480,900,True,False,False),
                ((500,122),480,0,False,False,True),
                ((600,192),480,900,False,True,True)]:
            self.guard.update(ticks,None,None,free,(512,available,None,2))
            self.assertEqual(self.guard.critical,cpu)
            self.assertEqual(self.window.allows(),download)
            self.assertEqual(self.window.allows(True),upload)

    def test_available_ram_and_real_temperature_sources(self):
        info=self.root/"meminfo"
        info.write_text("MemTotal: 4194304 kB\nMemFree: 1 kB\nMemAvailable: 786432 kB\n")
        self.assertEqual(store.memory_state(info),(4096,768))
        info.write_text("MemTotal: 4096 kB\nMemFree: 9 kB\n")
        with self.assertRaises(ValueError):store.memory_state(info)
        self.assertIsNone(store.temperature(self.root))
        for i,(name,reading) in enumerate([("nvme",93000),("coretemp",79000),("k10temp",84500),("zenpower",999999)]):
            device=self.root/"hwmon"/("hwmon"+str(i))
            device.mkdir(parents=True)
            (device/"name").write_text(name)
            (device/"temp1_input").write_text(str(reading))
        self.assertEqual(store.temperature(self.root),84.5)

    def test_memory_temperature_recovery_and_eco_override(self):
        r=self.guard
        for free,temp,flag,stop in [(400,63,"memory",False),(190,66,"memory",True),(340,66,"memory",True),
                                    (2048,80,"heat",False),(2048,90,"heat",True),(2048,84,"heat",True)]:
            r.metrics(8192,free,temp,4)
            self.assertIn(flag,r.report()["flags"])
            self.assertEqual(r.report()["hold"],stop)
            self.assertEqual(self.window.allows(True),not stop)
        r.metrics(8192,2048,60,8)
        self.assertEqual(r.report()["flags"],[])
        for total,cores in [(4096,8),(8192,2)]:
            r.metrics(total,2000,None,cores)
            self.assertTrue(r.report()["weak"])
            self.assertEqual(r.report()["limit"],512)
        r.apply_budget(dict(serial=7,mode="normal"))
        self.assertEqual(r.report()["limit"],0)
        r.apply_budget(dict(serial=6,mode="eco"))
        self.assertEqual(r.report()["limit"],0)
        r.metrics(4096,100,95,2)
        self.assertTrue(r.report()["hold"])
        r.metrics(16384,12000,None,8)
        r.apply_budget(dict(serial=8,mode="eco"))
        self.assertEqual(r.report()["limit"],512)

    async def test_month_persistence_reset_and_clock_rollback(self):
        owner="a"*64
        def status(limit=None):
            change=None if limit is None else dict(limitMiB=limit,mode="auto")
            with store.policy_lock():return store.monthly(store.STATE,owner,change=change)
        with patch.object(store.time,"strftime",return_value="2026-12"):
            status(1)
            for i in range(4):await self.window.debit(256*1024,bool(i%2))
            again=store.TransferWindow(owner)
            with self.assertRaises(ValueError):await again.require_budget()
            with self.assertRaises(ValueError):await again.debit(1,False)
            self.assertEqual(status()["sent"],524288)
            self.assertEqual(status()["received"],524288)
            self.assertTrue(status(1)["blocked"])
            self.assertFalse(status(2)["blocked"])
            await again.require_budget()
            await again.debit(1,False)
            self.assertTrue(status(1)["blocked"])
            self.assertEqual(status(0)["received"],524289)
            status(1)
        with patch.object(store.time,"strftime",return_value="2027-01"):
            row=status()
            self.assertFalse(row["blocked"])
            self.assertEqual((row["received"],row["sent"],row["limitMiB"]),(0,0,1))
            await again.debit(42,True)
        with patch.object(store.time,"strftime",return_value="2026-12"):
            self.assertEqual(status()["sent"],42)

    async def test_directional_budgets_are_independent(self):
        owner="a"*64
        def settings(**kw):
            with store.policy_lock():
                return store.monthly(store.STATE,owner,change=dict(limitMiB=4,mode="auto",**kw))
        settings(receiveMiB=1,sendMiB=2)
        for _ in range(4):await self.window.debit(256*1024,False)
        with self.assertRaises(ValueError):await self.window.debit(1,False)
        with self.assertRaises(ValueError):await self.window.require_budget()
        await self.window.require_budget(upload=True)
        self.assertTrue(self.window.allows(False))
        for _ in range(8):await self.window.debit(256*1024,True)
        with self.assertRaises(ValueError):await self.window.debit(1,True)
        self.assertTrue(self.window.allows(True))
        with self.assertRaises(ValueError):await self.window.require_budget(upload=True)
        self.assertFalse(settings()["blocked"])
        for bad in (-1,True,8388609):
            with self.assertRaises(ValueError):settings(sendMiB=bad)
        self.assertEqual(settings(receiveMiB=0)["sendMiB"],2)
        await self.window.debit(32,False)

    async def test_parallel_monthly_charges_separate_profiles(self):
        import asyncio
        token="a"*64
        with store.policy_lock():
            store.monthly(store.STATE,token,change=dict(limitMiB=1,mode="normal"))
        results=await asyncio.gather(*(store.TransferWindow(token).debit(200*1024,True)
                                     for _ in range(9)),return_exceptions=True)
        self.assertEqual(sum(r is None for r in results),5)
        self.assertTrue(all(r is None or isinstance(r,ValueError) for r in results))
        self.assertEqual(store.window_budget(store.STATE,token)["sent"],1000*1024)
        tor=store.TransferWindow(token,anonymous=True)
        await tor.debit(999,False)
        self.assertEqual(store.window_budget(store.tor_state(token),token)["received"],999)
        self.assertEqual(store.window_budget(store.STATE,"b"*64)["sent"],0)

    async def test_invalid_budget_refused_without_reset(self):
        token="a"*64
        for value in (True,1.5,-1,8388609):
            with self.assertRaises(ValueError):
                with store.policy_lock():
                    store.monthly(store.STATE,token,change=dict(limitMiB=value,mode="auto"))
        path=store.STATE/store.budget_key(token)
        path.write_text("{}")
        with self.assertRaises(ValueError):await self.window.debit(111,True)
        self.assertEqual(path.read_text(),"{}")

    async def test_shared_pacing_and_recovery(self):
        g=self.guard
        g.update(None,14,True,3000)
        import asyncio
        from unittest.mock import AsyncMock
        delay=AsyncMock()
        with patch.object(asyncio,"sleep",delay):
            await g.pace(192*1024,True)
            await g.pace(192*1024,False)
            delay.assert_not_called()
            await g.pace(192*1024,True)
            self.assertTrue(0<delay.await_args.args[0]<=.125)
            g.update(None,14,False,3000)
            await g.pace(192*1024,True)
            delay.assert_awaited_once()


class Replicas(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.parent=Path(temp.name)
        ctx=patch.object(store,"STATE",self.parent/"policy")
        ctx.start();self.addCleanup(ctx.stop)
        self.a,self.b=fixture(b"a"),fixture(b"b")

    def film(self,op,profile="fast",owner="1",remote=True,root=None,parts=None):
        root=root or fixture(b"index")
        return store.movie_job(dict(op="film-"+op,profile=profile,namespace=owner*64,
              remote=remote,cid=root[0],parts=parts if parts is not None else [self.a[0],self.b[0]]),
              io.BytesIO(root[1]))

    def queue(self,op="queue",root=None,**params):
        cid,data=root or fixture(b"index")
        command=dict(op="film-"+op,profile="fast",namespace="1"*64,cid=cid,
                     parts=[self.a[0],self.b[0]],remote=True,sizes=[1,1],title="Видео")
        command.update(params)
        return store.movie_job(command,io.BytesIO(data))

    def test_per_profile_schedule_and_midnight(self):
        import calendar
        rule=dict(enabled=True,days=1,start=1380,end=60,sharingPaused=False)
        monday=calendar.timegm((2026,12,14,0,0,0))
        for minute,expected in [(59,False),(1379,False),(1380,True),(1499,True),(1500,False),(2820,False)]:
            self.assertEqual(store.in_window(rule,monday+minute*60),expected)
        self.assertTrue(store.in_window(dict(rule,start=60),monday))
        self.queue("schedule",schedule=rule)
        self.assertEqual(self.queue()["schedule"],rule)
        self.assertNotIn("schedule",self.queue(profile="anon"))
        self.assertNotIn("schedule",self.queue(namespace="2"*64))
        for edit in (dict(days=0),dict(days=True),dict(days=128),dict(start=-1),dict(end=1440),dict(enabled=1),dict(extra=1)):
            with self.assertRaises(ValueError):self.queue("schedule",schedule={**rule,**edit})
        self.assertEqual(self.queue()["schedule"],rule)

    def test_shared_schedule_gate_keeps_manual_permissions(self):
        rule=dict(enabled=False,days=127,start=0,end=0,sharingPaused=True)
        self.queue("schedule",schedule=rule)
        for anon in (False,True):
            self.queue("schedule",schedule=rule,profile="anon" if anon else "fast")
            gate=store.TransferWindow("1"*64,anonymous=anon)
            self.assertTrue(gate.allows())
            self.assertFalse(gate.allows(True))
            self.assertFalse(self.queue(profile="anon" if anon else "fast")["paused"])

    def test_queue_requires_consent_and_respects_both_pauses(self):
        store.configure(self.parent,store.MIB,0)
        self.film("plan")
        with self.assertRaises(ValueError):self.queue("read",automatic=True)
        self.queue("plan",enqueue=True)
        self.queue("control",action="pause")
        self.queue("control",action="pause-all")
        self.queue("control",action="run-all")
        with self.assertRaises(ValueError):self.queue("read",automatic=True)
        self.queue("control",action="run")
        self.assertEqual(self.queue("read",automatic=True),fixture(b"index")[1])
        self.queue("control",action="pause-all")
        with self.assertRaises(ValueError):self.queue("plan",automatic=True)
        self.queue("forget")
        self.assertFalse(self.queue()["items"])

    def test_queue_persists_order_limit_and_isolates_owner(self):
        store.configure(self.parent,store.MIB,0)
        self.queue("plan",enqueue=True)
        second=fixture(b"second")
        self.queue("plan",second,enqueue=True)
        self.queue("control",second,action="first")
        self.queue("control",action="limit",limit=256)
        store.pin(*self.a)
        self.assertEqual(self.queue()["items"][0]["root"],second[0])
        self.assertEqual(self.queue()["items"][1]["done"],1)
        self.assertEqual(self.queue()["limit"],256)
        for other in (self.queue(namespace="2"*64),self.queue(profile="anon")):
            budget=other.pop("budget")
            self.assertRegex(budget["month"],r"^\d{4}-\d{2}$")
            self.assertEqual(budget,dict(month=budget["month"],mode="auto",limitMiB=0,received=0,sent=0,blocked=False,serial=0))
            self.assertEqual(other,dict(items=[],limit=0,paused=False))
        with self.assertRaises(ValueError):self.queue("plan",enqueue=True)
        for limit in [True,1,-1,65536,"256"]:
            with self.assertRaises(ValueError):self.queue("control",action="limit",limit=limit)

    def test_one_shared_capacity_for_manual_movies_and_private_sites(self):
        store.configure(self.parent,store.MIB,0)
        self.film("plan")
        roots=[fixture(bytes([n])) for n in range(8)]
        for root in roots[:7]:self.queue("control",root,action="site")
        with self.assertRaises(ValueError):self.queue("control",roots[7],action="site")
        self.queue("forget")
        self.queue("control",roots[7],action="site")
        self.assertEqual(len(self.queue()["items"]),8)

    def test_queue_offline_is_private_and_never_uses_replica_quota(self):
        roots=[fixture(bytes([n])) for n in range(9)]
        for root in roots[:8]:self.queue("control",root,action="site")
        with self.assertRaises(ValueError):self.queue("control",roots[8],action="site")
        with self.assertRaises(ValueError):self.queue("site-done",roots[0],stage="x")
        self.assertEqual(self.queue()["items"][0]["count"],0)
        self.queue("site-done",roots[0],stage=self.queue()["items"][0]["stage"])
        self.assertEqual(len(self.queue()["items"]),7)
        self.assertFalse(self.film("list"))
        self.assertIsNone(store.settings())

    def test_resume_only_missing_verified_parts_and_keep_index_private(self):
        store.configure(self.parent,store.MIB,0)
        self.assertEqual(self.film("plan"),[self.a[0],self.b[0]])
        store.pin(*self.a)
        self.assertEqual(self.film("list")[0]["present"],1)
        self.assertEqual(self.film("plan"),[self.b[0]])
        self.assertEqual(self.film("read"),fixture(b"index")[1])
        self.assertEqual([x["cid"] for x in store.status()["items"]],[self.a[0]])
        store.pin(*self.b)
        self.assertEqual(self.film("plan"),[])
        store.pin(*fixture(b"index"),film_parts=[self.a[0],self.b[0]])
        self.assertTrue(self.film("forget"))
        self.assertFalse(self.film("list"))
        self.assertEqual(store.read(self.a[0]),self.a[1])

    def test_resume_owner_profile_and_quota_isolation(self):
        state=store.tor_state("1"*64)
        store.configure(state,store.MIB,0,state=state)
        store.configure(self.parent,store.MIB,0)
        self.film("plan","anon")
        self.assertFalse(self.film("list","anon","2"))
        self.assertFalse(self.film("list","fast"))
        self.film("plan","fast",remote=False)
        self.assertFalse(self.film("list","fast","2"))
        with self.assertRaises(ValueError):self.film("read","fast")
        self.film("forget","fast")
        self.assertTrue(self.film("list","anon"))
        store.configure(state,0,0,state=state)
        with self.assertRaises(ValueError):self.film("read","anon")
        self.film("forget","anon")

    def test_no_index_if_volume_removed_or_changed_before_commit(self):
        store.configure(self.parent,store.MIB,0)
        self.film("plan")
        store.pin(*self.a)
        store.pin(*self.b)
        index=fixture(b"index")
        parts=[self.a[0],self.b[0]]
        store.fast_remove(self.b[0])
        with self.assertRaises(FileNotFoundError):store.pin(*index,film_parts=parts)
        self.assertFalse(store.available(index[0]))
        self.assertEqual(self.film("plan"),[self.b[0]])
        store.pin(*self.b)
        (Path(store.settings()["path"])/store.part_name(self.a[0],None)).write_bytes(self.b[1])
        with self.assertRaises(ValueError):store.pin(*index,film_parts=parts)
        with self.assertRaises(ValueError):self.film("plan")
        self.assertFalse(store.available(index[0]))

    def test_pending_job_limit_and_invalid_manifest(self):
        store.configure(self.parent,store.MIB,0)
        for parts in [[],[self.a[0]]*2,["../x"],[fixture(b"index")[0]]]:
            with self.assertRaises(ValueError):self.film("plan",parts=parts)
        for n in range(8):self.film("plan",root=fixture(bytes([n])))
        self.assertEqual(len(self.film("list")),8)
        with self.assertRaises(ValueError):self.film("plan")
        self.assertEqual(len(self.film("list")),8)

    def test_balancing_needs_consent_and_retains_pins(self):
        cfg=dict(automatic=True,balance=True,reserve=0,quota=1000)
        self.assertFalse(codec.needs_relief(cfg,899,1000,1))
        self.assertTrue(codec.needs_relief(cfg,900,1000,1))
        self.assertTrue(codec.needs_relief(cfg,1,100,1))
        self.assertTrue(codec.needs_relief(cfg,1,1000,256))
        self.assertFalse(codec.needs_relief(dict(cfg,balance=False),999,0,256))
        state=store.tor_state("9"*64)
        store.configure(state,store.MIB,0,state=state,automatic=True,balance=True)
        store.pin(*self.a,state=state,automatic=True)
        store.configure(state,len(self.a[1])+1,0,state=state)
        self.assertTrue(store.tor_status(state)["relief"])
        self.assertFalse(store.accepts(state,self.b[0],1))
        self.assertEqual(store.read(self.a[0],state=state),self.a[1])
        store.configure(state,store.MIB,0,state=state,automatic=False)
        self.assertFalse(store.tor_status(state)["balance"])
        store.configure(state,store.MIB,0,state=state,automatic=True,balance=True)
        self.assertTrue(store.accepts(state,self.b[0],len(self.b[1])))
        with self.assertRaises(ValueError):store.configure(state,1,0,state=state,balance=1)

    def test_tor_recommended_copy_respects_consent_and_revocation(self):
        state=store.tor_state("9"*64)
        def change(**flags):store.configure(state,store.MIB,0,state=state,automatic=True,**flags)
        change()
        with self.assertRaises(ValueError):store.pin(*self.a,state=state,via=True,automatic=True)
        for k in ("accept","assist","extend"):
            with self.assertRaises(ValueError):change(**{k:1})
        change(accept=True,assist=True,distribute=True,extend=True)
        self.assertTrue(store.tor_status(state)["extend"])
        change(striped=True)
        self.assertFalse(store.tor_status(state)["extend"])
        self.assertTrue(store.accepts(state,self.a[0],len(self.a[1])))
        change(accept=False)
        with self.assertRaises(ValueError):store.pin(*self.a,state=state,via=True,automatic=True)
        change(accept=True)
        store.pin(*self.a,state=state,via=True,automatic=True)
        store.configure(state,0,0,state=state)
        change()
        self.assertFalse(store.tor_status(state)["accept"] or store.tor_status(state)["assist"])
        self.assertEqual(store.read(self.a[0],state=state),self.a[1])
        self.assertEqual(store.tor_status(store.tor_state("7"*64))["items"],[])

    def test_fast_profile_inventory_is_separate(self):
        store.configure(self.parent,store.MIB,0)
        store.pin(*self.a)
        fast=store.status()
        self.assertEqual(fast["count"],1)
        self.assertEqual(fast["items"],[dict(cid=self.a[0],bytes=len(self.a[1]))])
        self.assertFalse(store.tor_status(store.tor_state("7"*64))["items"])

    def test_quota_suggestion_only_when_there_is_room_and_never_activates(self):
        for free,expected in [(8192,5120),(7168,5120),(7167,1024),(2560,512),(2176,128),(2048,0)]:
            self.assertEqual(codec.suggested_mib(free*store.MIB,0),expected)
        self.assertEqual(codec.suggested_mib(10*store.GIB,9*store.GIB),1024)
        self.assertEqual(codec.suggested_mib(3*store.GIB,0,2*store.GIB),0)
        state=store.tor_state("9"*64)
        status=store.tor_status(state)
        self.assertIn("suggestedMiB",status)
        self.assertFalse(status["automatic"] or status["quota"] or state.exists())

    def test_compact_pair_hash_removal_and_late_repair_consent(self):
        cid,data=fixture(os.urandom(1200000))
        pair=codec.encode_pair(data,cid,1)
        digest=hashlib.sha256(pair).hexdigest()
        def op(name,body=data,**kw):
            return store.tor_control(dict(op=name,namespace="7"*64,cid=cid,**kw),io.BytesIO(body))
        op("configure",quota=1,reserve=0,automatic=True)
        with self.assertRaises(ValueError):op("mirror",group=1,repair=True)
        with self.assertRaises(ValueError):op("mirror",pair,group=1,packed="0"*64)
        with self.assertRaises(ValueError):op("mirror",pair,group=0,packed=digest)
        with self.assertRaises(ValueError):op("pin",pair,group=1,packed=digest)
        self.assertEqual(op("mirror",pair,group=1,packed=digest)["used"],len(pair))
        op("unpin")
        op("configure",quota=1,reserve=0,automatic=True,repair=True)
        with self.assertRaises(ValueError):op("mirror",group=1,repair=True)
        with self.assertRaises(ValueError):op("mirror",pair,group=1,packed=digest)
        cid,data=fixture(b"replacement")
        op("configure",quota=1,reserve=8388608,automatic=True,repair=True)
        with self.assertRaises(ValueError):op("mirror",data,group=2,repair=True)
        op("configure",quota=1,reserve=0,automatic=True,repair=True)
        self.assertEqual(op("mirror",data,group=2,repair=True)["used"],codec.pair_size(len(data)))

    def test_every_four_of_six_with_padding_and_corruption(self):
        for size in (250,251,252,253):
            cid,data=fixture(bytes(range(size)))
            stripes={}
            for group in codec.GROUPS:
                pair=codec.encode_pair(data,cid,group)
                self.assertEqual(len(pair),codec.pair_size(len(data)))
                head,parts=codec.unpack_pair(pair,cid,group)
                stripes.update(parts)
                for bad in (pair[:-1],pair+b"x",pair[:-1]+bytes([pair[-1]^1])):
                    with self.assertRaises(ValueError):codec.unpack_pair(bad,cid,group)
                with self.assertRaises(ValueError):codec.unpack_pair(pair,cid,(group+1)%3)
                with self.assertRaises(ValueError):codec.unpack_pair(pair,self.a[0],group)
            for keys in itertools.combinations(range(6),4):
                self.assertEqual(codec.restore(head,{i:stripes[i] for i in reversed(keys)},cid),data)
            with self.assertRaises(ValueError):codec.restore(head,parts,cid)
            with self.assertRaises(ValueError):codec.restore(head,{i:stripes[i] for i in range(4)},self.b[0])
            with self.assertRaises(ValueError):codec.restore(head,{0:stripes[1],1:stripes[1],2:stripes[2],3:stripes[3]},cid)

    def test_pair_charged_at_stored_size_and_never_advertised_as_full(self):
        scope="d"*64
        state=store.tor_state(scope)
        cid,data=fixture(os.urandom(1500001))
        def action(op,**kw):
            return store.tor_control(dict(op=op,namespace=scope,cid=cid,**kw),io.BytesIO(data))
        action("configure",quota=1,reserve=0,automatic=True)
        for group in (True,-1,3,"0"):
            with self.assertRaises(ValueError):action("mirror",group=group)
        with self.assertRaises(ValueError):action("pin",group=1)
        with self.assertRaises(ValueError):action("mirror")
        self.assertTrue(store.accepts(state,cid,codec.pair_size(len(data))))
        record=action("mirror",group=2)
        self.assertEqual(record["used"],codec.pair_size(len(data)))
        self.assertEqual(record["items"],[dict(cid=cid,bytes=record["used"],group=2)])
        with self.assertRaises(ValueError):action("mirror",group=1)
        self.assertFalse(store.available(cid,state=state))
        with self.assertRaises(FileNotFoundError):store.read(cid,state=state)
        self.assertEqual(store.read(cid,state=state,group=2),codec.encode_pair(data,cid,2))
        action("configure",quota=0,reserve=0)
        with self.assertRaises(FileNotFoundError):store.read(cid,state=state,group=2)
        action("configure",quota=1,reserve=0,automatic=True)
        path=Path(store.settings(state)["path"])/(cid+".p2")
        path.write_bytes(path.read_bytes()[:-2])
        with self.assertRaises(ValueError):store.read(cid,state=state,group=2)
        self.assertEqual(action("unpin")["used"],0)
        with self.assertRaises(ValueError):action("mirror",group=2)

    def test_integrity_limit_and_restart(self):
        self.assertEqual(store.status()["quota"],0)
        with self.assertRaises(ValueError):store.pin(*self.a)
        store.configure(self.parent,len(self.a[1]),0)
        with self.assertRaises(ValueError):store.pin(self.b[0],self.a[1])
        with self.assertRaises(ValueError):store.pin(self.a[0],self.a[1][:-1]+b"x")
        store.pin(*self.a);store.pin(*self.a)
        self.assertEqual(store.read(self.a[0]),self.a[1])
        with self.assertRaises(ValueError):store.pin(*self.b)
        self.assertEqual(store.status()["additional"],0)
        store.configure(self.parent,len(self.a[1])*3,2**62)
        with self.assertRaises(ValueError):store.pin(*self.b)
        self.assertEqual(store.read(self.a[0]),self.a[1])
        store.configure(self.parent,0,0)
        with self.assertRaises(FileNotFoundError):store.read(self.a[0])

    def test_tor_requires_explicit_pins_and_separate_personas(self):
        alice,bob="1"*64,"2"*64
        cid,data=self.a
        def action(op,scope=alice,**kw):
            return store.tor_control(dict(namespace=scope,op=op,**kw),io.BytesIO(data))
        store.configure(self.parent,4096,0)
        store.pin(*self.a)
        state=store.tor_state(alice)
        self.assertEqual(action("status")["quota"],0)
        self.assertFalse(state.exists())
        with self.assertRaises(ValueError):action("pin",cid=cid)
        self.assertEqual(action("configure",quota=1,reserve=0)["items"],[])
        with self.assertRaises(ValueError):action("pin",cid=self.b[0])
        for _ in range(2):
            status=action("pin",cid=cid)
            self.assertEqual(status["items"],[dict(cid=cid,bytes=len(data))])
            self.assertEqual(status["additional"],store.MIB-len(data))
        self.assertEqual(store.read(cid,state=state),data)
        self.assertEqual(action("status",bob)["items"],[])
        self.assertFalse(store.available(cid,state=store.tor_state(bob)))
        self.assertEqual(action("configure",quota=0,reserve=0)["used"],len(data))
        with self.assertRaises(FileNotFoundError):store.read(cid,state=state)
        action("configure",quota=1,reserve=0)
        self.assertEqual(store.read(cid,state=state),data)
        path=Path(store.settings(state)["path"])/(cid+".car")
        path.write_bytes(data[:-1]+b"x")
        with self.assertRaises(ValueError):store.read(cid,state=state)
        self.assertEqual(action("unpin",cid=cid)["items"],[])
        self.assertFalse(path.exists())
        self.assertEqual(store.read(cid),data)

    def test_tor_limit_counts_car_overhead_and_preserves_existing_copies(self):
        cid,car=fixture(bytes(range(256))*8192)
        scope="5"*64
        state=store.tor_state(scope)
        def resize(mib):
            return store.tor_control(dict(namespace=scope,op="configure",quota=mib,reserve=0),None)
        def pin():
            return store.tor_control(dict(namespace=scope,op="pin",cid=cid),io.BytesIO(car))
        self.assertGreater(len(car),2*store.MIB)
        resize(2)
        with self.assertRaises(ValueError):pin()
        self.assertEqual(resize(3)["used"],0)
        self.assertEqual(pin()["used"],len(car))
        self.assertEqual(resize(1)["additional"],0)
        with self.assertRaises(ValueError):store.pin(*self.a,state=state)
        self.assertEqual(store.read(cid,state=state),car)
        self.assertEqual(resize(0)["used"],len(car))
        self.assertFalse(store.available(cid,state=state))

    def test_tor_scope_quota_reserve_and_file_count(self):
        for namespace in ("../policy","",None,"x"*64):
            with self.assertRaises(ValueError):store.tor_state(namespace)
        scope="3"*64
        state=store.tor_state(scope)
        for bad in (-1,True,8388609,1.5):
            with self.assertRaises(ValueError):
                store.tor_control(dict(namespace=scope,op="configure",quota=bad,reserve=0),None)
        store.configure(state,4096,2**62,state=state)
        with self.assertRaises(ValueError):store.pin(*self.a,state=state)
        store.configure(state,4096,0,state=state)
        store.pin(*self.a,state=state)
        with patch.object(store,"MAX_PINS",1):
            with self.assertRaises(ValueError):store.pin(*self.b,state=state)
        store.configure(state,0,0,state=state)
        with self.assertRaises(ValueError):
            store.tor_control(dict(namespace=scope,op="unpin",cid="../policy"),None)
        self.assertEqual(store.tor_status(state)["used"],len(self.a[1]))

    def test_mirror_command_distinguishes_io_failure_policy_and_invalid_car(self):
        import json,subprocess
        cid,data=self.a
        scope="7"*64
        def invoke(op,payload=b"",**args):
            command=json.dumps(dict(op=op,namespace=scope,cid=cid,**args)).encode()+b"\n"
            # В установленной сборке site_onion находится рядом со службой.
            launch="import runpy,sys;sys.path.insert(0,sys.argv.pop(1));runpy.run_path(sys.argv.pop(1),run_name='__main__')"
            return subprocess.run([sys.executable,"-I","-B","-c",launch,str(root/"scripts"),store.__file__,"tor"],
                                  input=command+payload,capture_output=True,timeout=10,
                                  env={**os.environ,"HOME":str(self.parent)})
        self.assertEqual(invoke("configure",quota=1,reserve=0,automatic=True).returncode,0)
        directory,=self.parent.rglob("altnet-replicas-*")
        offline=directory.with_name("disconnected")
        directory.rename(offline)
        try:
            self.assertEqual(invoke("mirror",data).returncode,75)
        finally:
            offline.rename(directory)
        self.assertEqual(invoke("mirror",data[:-1]+b"b").returncode,1)
        self.assertEqual(invoke("configure",quota=1,reserve=0,automatic=False).returncode,0)
        self.assertEqual(invoke("mirror",data).returncode,1)
        self.assertEqual(list(directory.iterdir()),[])
        self.assertEqual(invoke("configure",quota=1,reserve=0,automatic=True).returncode,0)
        # Повтор после утраченной квитанции должен вернуть ту же запись.
        for _ in range(2):
            reply=invoke("mirror",data)
            self.assertEqual(reply.returncode,0)
            self.assertEqual(json.loads(reply.stdout)["items"],[dict(cid=cid,bytes=len(data))])
        self.assertEqual(len(list(directory.iterdir())),1)

    def test_mirror_opt_in_is_distinct_from_quota_and_author_permission(self):
        scope="7"*64
        state=store.tor_state(scope)
        cid,data=self.a
        def action(op,**kw):
            return store.tor_control(dict(op=op,namespace=scope,cid=cid,**kw),io.BytesIO(data))
        flags=action("configure",quota=1,reserve=0,distribute=True)
        self.assertTrue(flags["distribute"])
        self.assertFalse(flags["automatic"])
        with self.assertRaises(ValueError):action("mirror")
        for bad in (1,"yes",{}):
            with self.assertRaises(ValueError):action("configure",quota=1,reserve=0,automatic=bad)
        flags=action("configure",quota=1,reserve=0,automatic=True,distribute=False)
        self.assertTrue(flags["automatic"])
        self.assertFalse(flags["distribute"])
        self.assertTrue(store.accepts(state,cid,len(data)))
        self.assertFalse(store.accepts(state,cid,store.MIB+1))
        self.assertFalse(store.accepts(state,cid,True))
        action("configure",quota=0,reserve=0)
        action("configure",quota=1,reserve=0)
        self.assertFalse(store.accepts(state,cid,len(data)))
        with self.assertRaises(ValueError):action("mirror")

    def test_author_must_choose_a_current_public_altnet_site(self):
        state=store.tor_state("9"*64)
        root=self.parent/"published-car"
        root.mkdir()
        cid="bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq"
        car=root/(cid+".car")
        car.write_bytes(b"example")
        (root/"current").write_text(cid+" tor")
        store.configure(state,0,0,state=state)
        self.assertIsNone(store.distributable(state))
        store.configure(state,0,0,state=state,distribute=True)
        self.assertEqual(store.distributable(state),{"cid":cid,"bytes":7})
        (root/"paused").touch()
        self.assertIsNone(store.distributable(state))
        (root/"paused").unlink()
        (root/"current").write_text(cid+" fast")
        self.assertIsNone(store.distributable(state))
        (root/"current").write_text(cid+" both")
        car.unlink()
        car.symlink_to(root/"current")
        self.assertIsNone(store.distributable(state))

    def test_removed_site_cannot_be_restored_by_background_job(self):
        scope="6"*64
        state=store.tor_state(scope)
        cid,data=self.a
        def action(op,**kw):
            return store.tor_control(dict(op=op,namespace=scope,cid=cid,**kw),io.BytesIO(data))
        action("configure",quota=1,reserve=0,automatic=True)
        self.assertEqual(action("mirror")["used"],len(data))
        self.assertFalse(store.accepts(state,cid,len(data)))
        self.assertEqual(action("unpin")["used"],0)
        action("configure",quota=2,reserve=0,automatic=True)
        self.assertFalse(store.accepts(state,cid,len(data)))
        with self.assertRaises(ValueError):action("mirror")
        self.assertTrue(store.accepts(state,self.b[0],len(self.b[1])))
        self.assertEqual(action("pin")["used"],len(data))

    def test_volume_and_competing_writers(self):
        store.configure(self.parent,len(self.a[1]),0)
        directory=Path(store.settings()["path"])
        (directory/(".pending-"+"a"*24)).write_bytes(b"abandoned")
        def put(value):
            try:store.pin(*value);return True
            except ValueError:return False
        with concurrent.futures.ThreadPoolExecutor(2) as workers:
            self.assertEqual(sorted(workers.map(put,[self.a,self.b])),[False,True])
        directory.rename(self.parent/"detached")
        directory.mkdir()
        with self.assertRaises(ValueError):store.pin(*self.a)
        self.assertFalse(list(directory.iterdir()))
        self.assertFalse(store.status()["online"])
        store.configure(self.parent,0,0)
        self.assertFalse(store.available(self.a[0]))
        directory.rmdir()
        directory.symlink_to(self.parent/"detached")
        with self.assertRaises(OSError):store.configure(self.parent,len(self.a[1]),0)


if __name__=="__main__":unittest.main()
