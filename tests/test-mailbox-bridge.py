"""Проверки разрешения службы мостов. Только локальные сокеты и вымышленные строки."""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'browser/tor-browser/linux'), str(ROOT/'scripts')]
import mailbox_bridge as bridge
import anonymous_tor_session as sessions
from anonymous_tor_session import PrivateTorSession
from bridge_tor import Health

FP = 'A'*40
FIRST = 'webtunnel 192.0.2.1:443 '+FP+' url=https://example.invalid/fixture'
SECOND = FIRST.replace(FP,'B'*40).replace('192.0.2.1','192.0.2.2')

@unittest.skipUnless(sys.platform.startswith('linux'), 'Нужны локальные сокеты Linux')
class BridgeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory(dir='/dev/shm')
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.state = base/'state'
        self.runtime = base/'run'
        self.state.mkdir(mode=0o700)
        self.runtime.mkdir(mode=0o700)
        self.marker = self.state/'enabled'
        self.marker.write_text('true')
        self.marker.chmod(0o600)
        directory = self.state/'session-test_123'
        directory.mkdir(mode=0o700)
        self.config = directory/'torrc'
        self.config.write_text('Bridge '+FIRST+'\nBridge '+SECOND+'\n')
        self.config.chmod(0o600)
        instance = SimpleNamespace(directory=directory,lines=[FIRST,SECOND],process=SimpleNamespace(poll=lambda:None))
        self.manager = SimpleNamespace(active=instance,active_port=1,stop=threading.Event(),misses=0,
            lock=threading.RLock(),mailbox_readers=0,
            epoch=1,paused=False,health=Health(100,frozenset([FP]),1,True,True))
        self.control = self.runtime/'control'
        stubs = patch.multiple(bridge,STATE=self.state,CONTROL=self.control)
        stubs.start()
        self.addCleanup(stubs.stop)
        self.closed = asyncio.Event()
        async def handler(reader,writer):
            try:
                if json.loads(await reader.readline())==['mailbox-watch',None]:
                    try:
                        await bridge.watch(self.manager,reader,writer)
                    except (ConnectionResetError,BrokenPipeError):
                        # Как в bridge_runtime.guarded, клиент мог закрыть сокет во время heartbeat.
                        pass
            finally:
                writer.close()
                self.closed.set()
        server = await asyncio.start_unix_server(handler,self.control)
        self.addAsyncCleanup(server.wait_closed)
        self.addCleanup(server.close)

    async def lease(self):
        lease = await asyncio.to_thread(bridge.BridgeLease)
        self.addCleanup(lease.close)
        return lease

    async def test_closed_client_releases_slot_with_unread_heartbeat(self):
        lease=await self.lease()
        await asyncio.sleep(1.4)
        lease.close()
        await asyncio.wait_for(self.closed.wait(),2)
        self.assertEqual(self.manager.mailbox_readers,0)
        self.assertTrue((await self.lease()).current())

    async def test_slow_status_never_blocks_heartbeat_or_other_leases(self):
        from bridge_runtime import read_status
        lease = await self.lease()
        second = await self.lease()
        self.assertEqual(self.manager.mailbox_readers,2)
        second.close()
        await asyncio.wait_for(self.closed.wait(),2)
        self.assertEqual(self.manager.mailbox_readers,1)
        entered, release = threading.Event(),threading.Event()
        def delayed():
            with self.manager.lock:
                entered.set()
                release.wait(7)
                return {'progress':100}
        self.manager.public_status = delayed
        exchange = SimpleNamespace(policy='off',trusted=lambda:())
        pending = asyncio.create_task(read_status(self.manager,exchange))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait,1))
            for _ in range(5):
                await asyncio.sleep(.9)
                self.assertTrue(lease.current())
                self.assertFalse(pending.done())
        finally:
            release.set()
        self.assertEqual((await pending)['progress'],100)
        self.assertTrue(lease.current())

    async def test_first_failed_probe_revokes_lease_even_if_same_tor_recovers(self):
        lease = await self.lease()
        self.manager.misses = 1
        await asyncio.wait_for(self.closed.wait(),2)
        self.assertEqual(self.manager.mailbox_readers,0)
        self.manager.misses = 0
        self.assertFalse(lease.current())
        self.assertFalse(bridge.direct_allowed())
        self.assertTrue((await self.lease()).current())

    async def test_only_confirmed_bridge_and_fixed_executable(self):
        lease = await self.lease()
        with patch.object(bridge,'BUNDLED',Path('/usr/bin/true')):
            lines = lease.config()
        self.assertEqual(lines,['UseBridges 1','ClientTransportPlugin webtunnel exec /usr/bin/true','Bridge '+FIRST])
        with patch.object(bridge,'inspect',return_value=self.manager.health):
            self.assertEqual(lease.confirmed(None),'webtunnel')
        for health in (Health(100,frozenset(['B'*40]),1,True,True),Health(100,{FP},1,False,True),
                       Health(100,{FP},1,True,False),Health(80,{FP},1,True,True)):
            with patch.object(bridge,'inspect',return_value=health):
                self.assertIsNone(lease.confirmed(None))
        with patch.object(bridge,'BUNDLED',self.config):
            with self.assertRaises(ValueError):
                lease.config()

    async def test_stalled_bridge_retry_obeys_pause_and_resets_on_new_attempt(self):
        lease=await self.lease()
        with patch.object(bridge,'inspect',return_value=Health(progress=10,bridges_enabled=True)):
            self.assertIsNone(lease.confirmed(None))
            self.assertFalse(lease.bootstrap_stalled())
            lease._boot.advanced-=46
            self.assertIsNone(lease.confirmed(None))
            self.assertTrue(lease.bootstrap_stalled())
            target=self.state/'empty'
            target.mkdir(mode=0o700)
            lease.seed_directory(target)
            self.assertFalse(lease.bootstrap_stalled())
            lease.confirmed(None)
            lease._boot.advanced-=46
            lease.confirmed(None)
            self.assertTrue(lease.bootstrap_stalled())
            self.manager.paused=True
            await asyncio.wait_for(self.closed.wait(),2)
            self.assertFalse(lease.bootstrap_stalled())
            self.assertFalse(bridge.direct_allowed())

    async def test_pause_invalidates_existing_lease_without_direct_fallback(self):
        lease = await self.lease()
        self.manager.paused = True
        await asyncio.wait_for(self.closed.wait(),2)
        self.assertFalse(lease.current())
        self.assertFalse(bridge.direct_allowed())
        with self.assertRaises(ValueError):
            await self.lease()
        self.manager.paused = False
        self.assertTrue((await self.lease()).current())
        self.assertFalse(lease.current())

    async def test_additional_hop_preserves_session_but_removing_issued_one_revokes_it(self):
        lease = await self.lease()
        self.manager.health.hops = frozenset([FP,'B'*40])
        await asyncio.sleep(.35)
        self.assertTrue(lease.current())
        self.assertEqual(lease._lines,(FIRST,))
        self.manager.health.hops = frozenset(['B'*40])
        await asyncio.wait_for(self.closed.wait(),2)
        self.assertFalse(lease.current())

    async def test_only_public_directory_data_copied_and_isolated(self):
        lease = await self.lease()
        source = self.config.parent/'data'
        target = self.state/'new'
        source.mkdir(mode=0o700)
        target.mkdir(mode=0o700)
        for name in ('cached-certs','cached-microdesc-consensus','cached-microdescs','state',
                     'control_auth_cookie','hs_ed25519_secret_key','unverified-microdesc-consensus'):
            (source/name).write_text(name)
            (source/name).chmod(0o600)
        (source/'cached-microdescs.new').symlink_to(source/'state')
        (source/'cached-microdescs').chmod(0o644)
        lease.seed_directory(target)
        self.assertEqual({p.name for p in target.iterdir()},{'cached-certs','cached-microdesc-consensus'})
        for item in target.iterdir():
            self.assertEqual(item.stat().st_mode & 0o777,0o600)
            self.assertEqual(item.read_text(),item.name)
            self.assertFalse(item.samefile(source/item.name))
        lease.close()
        with self.assertRaises(ValueError):
            lease.seed_directory(target)

    async def test_socket_and_marker_independently_block_direct_mode(self):
        self.control.unlink()
        self.assertFalse(bridge.direct_allowed())
        self.marker.unlink()
        self.assertTrue(bridge.direct_allowed())
        self.marker.symlink_to(self.state/'missing')
        self.assertFalse(bridge.direct_allowed())
        self.marker.unlink()
        self.control.touch()
        self.assertFalse(bridge.direct_allowed())

    async def test_lost_heartbeat_or_replaced_marker(self):
        first = await self.lease()
        with patch.object(bridge.time,'monotonic',return_value=first._until+1):
            self.assertFalse(first.current())
        second = await self.lease()
        self.marker.unlink()
        self.marker.write_text('true')
        self.marker.chmod(0o600)
        self.assertFalse(second.current())
        self.assertFalse(first.current())

    async def test_reject_modified_config_and_unsafe_file(self):
        self.config.write_text('Bridge '+SECOND+'\n')
        with self.assertRaises(ValueError):
            await self.lease()
        self.config.write_text('Bridge '+FIRST+'\n')
        self.config.chmod(0o644)
        with self.assertRaises(ValueError):
            await self.lease()
        self.config.chmod(0o600)
        self.config.rename(self.state/'old')
        self.config.symlink_to(self.state/'old')
        with self.assertRaises(OSError):
            await self.lease()

    async def test_unavailable_manager_or_missed_route(self):
        for name,value in [('misses',1),('active_port',0),('health',Health()),('active',None)]:
            with patch.object(self.manager,name,value):
                with self.assertRaises(ValueError):
                    await self.lease()
        self.manager.stop.set()
        with self.assertRaises(ValueError):
            await self.lease()

    @unittest.skipUnless(Path('/usr/bin/tor').is_file(), 'Нужен Tor в Ubuntu')
    async def test_network_stays_disabled_without_both_confirmations(self):
        for reply in (b'UseBridges=0\nDisableNetwork=1',b'UseBridges=1',b'DisableNetwork=1'):
            lease = await self.lease()
            seen = []
            original = sessions.command
            def control(stream, request):
                if request == b'GETCONF UseBridges DisableNetwork':
                    seen.append(set(original(stream,request).splitlines()))
                    return reply
                if request.startswith(b'SETCONF'):
                    seen.append('unexpected')
                    raise ValueError()
                return original(stream,request)
            with patch.object(bridge,'BUNDLED',Path('/usr/bin/true')),patch.object(sessions,'command',control):
                tor = PrivateTorSession(mode='bridge',bridge=lease,current=lambda:True,policy_current=lambda mode:True)
                try:
                    await asyncio.to_thread(tor._watcher.join,6)
                    self.assertFalse(tor._watcher.is_alive())
                    self.assertFalse(tor.ready())
                    self.assertEqual(seen,[{b'UseBridges=1',b'DisableNetwork=1'}])
                    self.assertFalse(tor._root.exists())
                finally:
                    tor.terminate()
                    lease.close()

    async def test_bad_metadata_and_stale_or_fake_permission(self):
        for slots in ([1,0],[0,0],[True],[-1],[2],[],[0]*17):
            with self.assertRaises(ValueError):
                bridge._load(dict(session=self.config.parent.name,slots=slots,digest=bridge._digest([FIRST])))
        with self.assertRaises(ValueError):
            bridge._load(dict(session='../outside',slots=[0],digest=bridge._digest([FIRST])))
        lease = await self.lease()
        lease.close()
        for arg in (None,lease,SimpleNamespace(current=lambda:True)):
            with self.assertRaises(ValueError):
                PrivateTorSession(mode='bridge',bridge=arg,current=lambda:True,policy_current=lambda mode:True)


if __name__ == '__main__':
    unittest.main()
