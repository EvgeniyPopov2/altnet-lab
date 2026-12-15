#!/usr/bin/env python3
"""State-machine regressions; optional signed peer delivery with a real vendor seed."""
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from bridge_manager import Manager, manual_lines
from bridge_sources import Sources
from bridge_tor import Health, inspect
from bridge_power import Budget

def line(n):
    return f"obfs4 1.1.1.1:443 {n:040X} cert={'A' * 70} iat-mode=0"


class Probe:
    def __init__(self, root, tor, pt, lines):
        self.lines = lines
        self.process = SimpleNamespace(poll=lambda: None)
        self.result = Health()
        self.closed = False

    def health(self):
        return self.result

    def confirm(self):
        self.result = Health(100, frozenset([self.lines[0].split()[2]]), 1234)

    def close(self):
        self.closed = True


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now = 100
        self.sources = SimpleNamespace(current={"bridges": [line(1), line(2)], "sha256": "a"}, status="cache")
        self.manager = Manager(Path(self.tmp.name), self.sources, "tor", "pt", factory=Probe, clock=lambda: self.now)

    def connected(self):
        m = self.manager
        m.step()
        m.candidate.confirm()
        m.step()
        self.assertTrue(m.public_status()["connected"])
        return m.active

    def test_loss_selects_reserve_and_requires_built_circuit(self):
        old = self.connected()
        old.result = Health(100)
        self.manager.step()
        self.manager.step()
        self.assertEqual(self.manager.active_port, 0)
        self.assertTrue(old.closed)
        self.assertEqual(self.manager.candidate.lines, [line(2)])
        self.manager.candidate.confirm()
        self.manager.step()
        self.assertTrue(self.manager.public_status()["connected"])

    def test_exit_failure_preserves_mail_and_explicit_switch_still_works(self):
        old = self.connected()
        m = self.manager
        m.mailbox_readers = 1
        for _ in range(2):
            m.route_result(old,1234,"unreachable")
        self.assertEqual(m.public_status()["internet"],"unreachable")
        self.assertEqual(m.public_status()["checks"]["deferred"],1)
        self.assertFalse(m.queued)
        m.request("switch")
        m.step()
        m.candidate.confirm()
        m.step()
        self.assertIsNot(m.active,old)
        m.route_result(old,1234,"unreachable")
        self.assertEqual(m.route_state,"checking")
        self.assertEqual(m.checks["starts"],2)

    def test_subscription_cancels_exit_only_trial_even_when_already_ready(self):
        old = self.connected()
        m = self.manager
        for stage in ("queued","probing","unoccupied"):
            for _ in range(2):
                m.route_result(old,1234,"unreachable")
            self.assertTrue(m.queued)
            self.assertFalse(m.public_status()["userAction"])
            if stage!="queued":
                m.step()
                candidate=m.candidate
                candidate.confirm()
            m.mailbox_readers=int(stage!="unoccupied")
            m.step()
            m.mailbox_readers=0
            self.assertFalse(m.queued or m.candidate)
            if stage=="unoccupied":
                self.assertIs(m.active,candidate)
            else:
                self.assertIs(m.active,old)
                if stage=="probing":self.assertTrue(candidate.closed)

    def test_subscriber_does_not_override_bridge_loss_or_catalog_change(self):
        old = self.connected()
        m = self.manager
        m.mailbox_readers = 1
        old.result = Health(100,socks=1234)
        m.step()
        self.assertFalse(m.public_status()["connected"])
        self.assertEqual(m.checks["circuit"],1)
        old.confirm()
        m.step()
        self.assertTrue(m.public_status()["connected"])
        self.sources.current["bridges"]=[line(3)]
        m.catalog_changed()
        m.step()
        m.candidate.confirm()
        m.step()
        self.assertIsNot(m.active,old)
        m.active.process.poll=lambda:1
        m.active.result=Health()
        m.step()
        self.assertFalse(m.active)
        self.assertEqual(m.checks["process"],1)

    def test_early_stall_requires_reserve_and_preserves_directory_download(self):
        m = self.manager
        m.budget = lambda: ("battery",1)
        m.step()
        first=m.candidate
        first.result=Health(10,bridges_enabled=True)
        m.step()
        self.now+=46
        m.step()
        self.assertIs(m.candidate,first)
        m.snowflake="pt"
        self.sources.current["snowflake"]=["snowflake 192.0.2.1:443 " + "C"*40 + " url=opaque"]
        m.step()
        self.assertTrue(first.closed)
        self.now=m.next_try+1
        m.step()
        reserve=m.candidate
        self.assertTrue(reserve.lines[0].startswith("snowflake "))
        reserve.result=Health(45,bridges_enabled=True)
        m.step()
        self.now+=46
        m.step()
        self.assertIs(m.candidate,reserve)

    def test_bad_manual_rolls_back_and_duplicate_requests_coalesce(self):
        old = self.connected()
        m = self.manager
        m.request("manual", "Bridge " + line(3))
        with self.assertRaises(ValueError):
            m.request("switch")
        m.step()
        self.now += 181
        m.step()
        self.assertIs(m.active, old)
        self.assertTrue(m.active_port)
        self.assertNotIn("manual", m.saved)
        self.assertNotIn("cert=", json.dumps(m.public_status()))

    def test_switch_excludes_active_then_keeps_old_for_grace(self):
        old = self.connected()
        m = self.manager
        m.request("switch")
        m.step()
        self.assertEqual(m.candidate.lines, [line(2)])
        m.candidate.confirm()
        m.step()
        self.assertFalse(old.closed)
        self.now += 31
        m.step()
        self.assertTrue(old.closed)

    def test_switch_continues_with_signed_transport_after_bad_reserve(self):
        m = self.manager
        old = self.connected()
        m.snowflake = "pt"
        m.sources.current["snowflake"] = ["snowflake 192.0.2.1:443 " + "C"*40 + " url=opaque"]
        m.request("switch")
        m.step()
        self.now += 181
        m.step()
        m.step()
        self.assertIs(m.active, old)
        self.assertTrue(m.candidate.lines[0].startswith("snowflake "))
        m.candidate.confirm()
        m.step()
        self.assertEqual(m.phase, "ready")

    def test_manual_success_and_pause_survive_restart(self):
        self.connected()
        m = self.manager
        m.request("manual", line(3))
        m.step()
        m.candidate.confirm()
        m.step()
        self.assertEqual(m.saved["manual"], [line(3)])
        m.request("pause")
        new = Manager(Path(self.tmp.name), self.sources, "tor", "pt", factory=Probe)
        new.step()
        self.assertEqual(new.public_status()["phase"], "paused")
        self.assertIsNone(new.candidate)
        new.request("resume")
        new.step()
        self.assertEqual(new.candidate.lines, [line(3)])

    def test_manual_webtunnel_mixed_list_and_restart(self):
        web = f"webtunnel [2001:db8::1]:443 {'B'*40} url=https://bridge.example/path ver=0.0.1"
        self.assertEqual(manual_lines("Bridge " + web), [web])
        with self.assertRaises(ValueError):
            self.manager.request("manual", web)
        for bad in (web.replace("https:", "http:"), web.replace("bridge.example", "u@bridge.example"),
                    web.replace("/path", "/path#secret"), web + " other=1", web.replace("ver=0.0.1", "url=https://other.example/p")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                manual_lines(bad)
        manager = Manager(Path(self.tmp.name), self.sources, "tor", "lyrebird", factory=Probe)
        manager.request("manual", line(3) + "\n" + web)
        manager.step()
        manager.candidate.result = Health(100, frozenset(["B"*40]), 1234)
        manager.step()
        self.assertEqual(manager.public_status()["transport"], "webtunnel")
        self.assertNotIn("/path", json.dumps(manager.public_status()))
        restored = Manager(Path(self.tmp.name), self.sources, "tor", "lyrebird", factory=Probe)
        restored.step()
        self.assertEqual(restored.candidate.lines, [web])

    def test_stalled_bootstrap_uses_alternative_transport(self):
        m = self.manager
        m.snowflake = "snowflake"
        m.sources.current["snowflake"] = ["snowflake 192.0.2.1:443 " + "C"*40 + " url=opaque"]
        m.step()
        self.now += 86
        m.step()
        self.assertEqual(m.phase, "waiting")
        self.now = m.next_try + 1
        m.step()
        self.assertTrue(m.candidate.lines[0].startswith("snowflake "))

    def test_bootstrap_leaves_independent_reserves_and_rotates_past_dead_group(self):
        m = self.manager
        m.sources.current["bridges"] = [line(n) for n in range(1, 8)]
        m.step()
        first = set(m.candidate.lines)
        self.assertEqual(len(first), 3)
        self.now += 181
        m.step()
        self.now = m.next_try + 1
        m.step()
        self.assertTrue(first.isdisjoint(m.candidate.lines))

    def test_repeated_tls_failures_advance_without_waiting_for_stall_timeout(self):
        m = self.manager
        m.step()
        m.candidate.result = Health(10, repeated_failure=True)
        self.now += 26
        m.step()
        self.assertEqual(m.phase, "waiting")

    def test_rejects_multiple_config_directives(self):
        with self.assertRaises(ValueError):
            manual_lines(line(3) + "\nUseBridges 0")

    def test_delayed_parallel_trial_cancels_loser_and_keeps_single_route(self):
        m = self.manager
        m.budget = lambda: ("mains", 2)
        m.sources.current["bridges"] = [line(n) for n in range(1, 7)]
        m.step()
        first = m.candidate
        self.now += 11
        m.step()
        self.assertEqual(len(m.trials), 1)
        self.now += 2
        m.step()
        second = m.trials[1].instance
        self.assertTrue(set(first.lines).isdisjoint(second.lines))
        self.now += 5
        m.step()
        self.assertEqual(len(m.trials), 2)
        second.confirm()
        m.step()
        self.assertTrue(first.closed)
        self.assertIs(m.active, second)
        self.assertEqual(m.public_status()["probes"], 0)

    def test_unplug_cancels_extra_and_keeps_more_advanced_trial(self):
        m = self.manager
        m.budget = lambda: ("mains", 2)
        m.sources.current["bridges"] = [line(n) for n in range(1, 7)]
        m.step()
        self.now += 13
        m.step()
        first, other = [x.instance for x in m.trials]
        other.result = Health(25)
        m.step()
        m.budget = lambda: ("battery", 1)
        m.step()
        self.assertTrue(first.closed)
        self.assertIs(m.candidate, other)
        self.now += 14
        m.step()
        self.assertEqual(len(m.trials), 1)

    def test_power_cpu_and_user_limit(self):
        with patch("bridge_power.power_source", return_value="mains"), \
             patch("bridge_power.cpu_times", side_effect=[(100, 20), (200, 30), (300, 120)]), \
             patch("bridge_power.time.monotonic", side_effect=[0, 10, 20]):
            budget = Budget()
            self.assertEqual([budget(), budget(), budget()], [("sampling", 1), ("cpu", 1), ("mains", 2)])
        for source in ("battery", "saver", "unknown"):
            with patch("bridge_power.power_source", return_value=source), patch("bridge_power.cpu_times", return_value=(100,20)):
                self.assertEqual(Budget()(), (source, 1))
        with patch("bridge_power.power_source", return_value="mains"), \
             patch("bridge_power.cpu_times", side_effect=[(100, 20), (200, 115)]), \
             patch("bridge_power.time.monotonic", side_effect=[0, 10]):
            limited = Budget(1)
            limited()
            self.assertEqual(limited(), ("mains", 1))

    def test_linked_conflux_counts_but_padding_and_unlinked_circuits_do_not(self):
        for purpose, expected in (("GENERAL", True), ("CONFLUX_LINKED", True), ("CONFLUX_UNLINKED", False), ("CIRCUIT_PADDING", False)):
            fp = line(1).split()[2]
            replies = [b"UseBridges=1", b"status/bootstrap-phase=NOTICE PROGRESS=100\nstatus/circuit-established=1",
                       ("Bridge=" + line(1)).encode(), f"8 BUILT ${fp}~test,${fp}~exit PURPOSE={purpose}".encode()]
            with patch("bridge_tor.command", side_effect=replies):
                self.assertEqual(inspect(None).ready, expected)


@unittest.skipUnless(all(os.environ.get(k) for k in ("ALTNET_SEED", "ALTNET_KEYRING")), "provide signed vendor fixture")
class PeerTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "posix", "Импорт файлов из нативной панели Ubuntu")
    def test_offline_file_import_survives_restart_and_rejects_bad_replacement(self):
        seed = Path(os.environ["ALTNET_SEED"])
        archive = next(seed.glob("*.tar.gz"))
        paths = [str(archive) + ".asc", str(archive)]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def sources():
                return Sources(root/"public", Path(os.environ["ALTNET_KEYRING"]),
                               os.environ.get("ALTNET_GPGV", "gpgv"), official=False)
            manager = Manager(root, sources(), "tor", "lyrebird", factory=Probe)
            manager.request("pause")
            with self.assertRaises(ValueError):
                manager.import_catalog(paths)
            manager.request("resume")
            manager.import_catalog(paths)
            current = manager.sources.current
            self.assertEqual(manager.sources.status, "imported")
            self.assertTrue(current["bridges"])
            bad = root / (archive.name + ".asc")
            bad.write_bytes(b"invalid")
            with self.assertRaises(ValueError):
                manager.import_catalog([str(archive), str(bad)])
            bad.unlink()
            bad.symlink_to(paths[0])
            with self.assertRaises(OSError):
                manager.import_catalog([str(archive), str(bad)])
            restored = sources()
            restored.bootstrap(None)
            self.assertEqual(restored.status, "cache")
            self.assertEqual(restored.current, current)
    @unittest.skipUnless(os.name == "nt", "Windows stdin inheritance regression")
    def test_signed_catalog_verification_with_open_control_stdin(self):
        import subprocess
        import time
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "verified"
            code = r'''import sys,threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from bridge_sources import Sources
t = threading.Thread(target=lambda: sys.stdin.buffer.read(1), daemon=True)
t.start()
s = Sources(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], official=False)
s.bootstrap(Path(sys.argv[5]))
if not s.current: raise RuntimeError("catalog verification failed")
Path(sys.argv[6]).write_text("ok")
t.join(10)
'''
            command = [sys.executable, "-B", "-c", code, str(Path(__file__).resolve().parents[1] / "scripts"),
                       str(Path(tmp) / "public"), os.environ["ALTNET_KEYRING"], os.environ.get("ALTNET_GPGV", "gpgv"),
                       os.environ["ALTNET_SEED"], str(marker)]
            child = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                deadline = time.monotonic() + 20
                while not marker.exists() and child.poll() is None and time.monotonic() < deadline:
                    time.sleep(.1)
                self.assertTrue(marker.exists(), "Catalog verification blocked while the control stream was open")
            finally:
                if child.poll() is None:
                    try:
                        child.stdin.write(b"x")
                        child.stdin.flush()
                    except BrokenPipeError:
                        pass
                try:
                    child.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
                child.stdin.close()
            self.assertEqual(child.returncode, 0)

    def test_verified_cache_works_with_no_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            key = Path(os.environ["ALTNET_KEYRING"])
            gpgv = os.environ.get("ALTNET_GPGV", "gpgv")
            first = Sources(root / "one", key, gpgv)
            first.bootstrap(Path(os.environ["ALTNET_SEED"]))
            self.assertIsNotNone(first.current)
            second = Sources(root / "one", key, gpgv, ["http://127.0.0.1:12345"], lan=True)
            with patch("bridge_sources.fetch", side_effect=AssertionError("unexpected network request")):
                second.bootstrap(None)
                self.assertFalse(second.refresh(lambda: False))
            self.assertEqual(second.status, "waiting_tor")
            self.assertEqual(second.current, first.current)


class SourcePolicyTests(unittest.TestCase):
    def test_no_tor_means_no_source_connection_or_discovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Sources(Path(tmp) / "public", Path(tmp) / "key", "gpgv",
                             ["http://127.0.0.1:17862"], lan=True)
            with patch("socket.create_connection", side_effect=AssertionError("direct connection")), \
                 patch("socket.socket", side_effect=AssertionError("discovery")):
                self.assertFalse(source.refresh(lambda: False))
            self.assertEqual(source.status, "waiting_tor")

    def test_catalog_requests_use_tor_and_never_neighbors(self):
        from bridge_sources import ARCHIVE, DIST, INDEX
        with tempfile.TemporaryDirectory() as tmp:
            source = Sources(Path(tmp) / "public", Path(tmp) / "key", "gpgv",
                             ["http://127.0.0.1:17862"], lan=True, route=lambda: 9150)
            def fail(url, dest, limit, cancelled, port):
                self.assertEqual(port, 9150)
                raise OSError("Tor unavailable")
            with patch("bridge_sources.fetch", side_effect=fail) as fetch:
                self.assertFalse(source.refresh(lambda: False))
                self.assertEqual([call.args[0] for call in fetch.call_args_list], [INDEX, DIST, ARCHIVE])
            self.assertEqual(source.status, "unavailable")

    def test_direct_http_and_arbitrary_hosts_are_rejected(self):
        from bridge_sources import fetch
        with tempfile.TemporaryDirectory() as tmp:
            for url in ("http://127.0.0.1:17862/v1/catalog", "https://example.com/", "https://download.torproject.org:444/"):
                with self.subTest(url=url), self.assertRaises(ValueError), \
                     patch("socket.create_connection", side_effect=AssertionError("unexpected network")):
                    fetch(url, Path(tmp) / "download", 100, lambda: False, 9150)


if __name__ == "__main__":
    unittest.main()

