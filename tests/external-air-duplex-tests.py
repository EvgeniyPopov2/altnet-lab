"""Локальные отрицательные проверки WAN-измерителя; сеть и Pulse не запускаются."""
from contextlib import contextmanager, nullcontext
import copy
import json
from pathlib import Path
import runpy
import subprocess
import stat
import tempfile
import types
import unittest
from unittest.mock import patch

qa = runpy.run_path(str(Path(__file__).with_name("external-air-duplex.py")))
scope = qa["runner"].__globals__



def native_inactive():
    return {"nativeReadbackComplete": True, "nativeControlPresent": False,
            "nativeLocalActive": False, "nativePending": False, "nativeReconnecting": False}

def train(seconds=60):
    n = seconds // 4
    return {"seconds": seconds, "phrases": n, "phraseSequence": [i % 3 for i in range(n)],
            "phraseSeconds": [1.5 + 4*i for i in range(n)], "sequenceBreaks": 0,
            "interiorPhrases": n, "completeInterior": n, "threePartMatches": n,
            "unmatchedStartSeconds": 1.5, "unmatchedEndSeconds": 2.5}


def speech(seconds=60):
    return {"output": train(seconds), "microphone": train(seconds)}


def report():
    data = qa["new_report"]("node1")
    data["consentPreflight"] = {"gestureRejected": True, "nativeInactive": True}
    for phase, seconds in qa["PHASES"].items():
        height = 360 if phase == "limited" else 720
        data["phases"][phase] = {"observationComplete": True, "sameSession": True,
            "video": {"motionVerified": True, "clock": "ChromeUtils.now-v1", "clockResolutionMs": .001,
                      "maxFrameGapMs": 99}, "visibleFps": 29.8,
            "stageCounts": dict.fromkeys(("sent", "acked", "received", "panel"), 1700),
            "samples": [{"height": height} for _ in range(10)], "speech": speech(seconds),
            "speechVerdict": {"passed": True}}
    data["continuous"] = speech(240)
    data["continuousVerdict"] = {"passed": True}
    data["sweepVerdict"] = qa["verdict"](data)
    data["outage"] = {"recoveryVerdict": {"passed": True}}
    data.update(completed=True, passed=True, mediaCleanup={"passed": True}, cameraFixtureCleanup=True)
    return data


class EvidenceTests(unittest.TestCase):
    def test_missing_or_failed_gesture_proof_cannot_pass(self):
        for value in (None, {}, {"gestureRejected": False, "nativeInactive": True},
                      {"gestureRejected": True, "nativeInactive": False}):
            row = report()
            row["consentPreflight"] = value
            self.assertIn("consent:unverified", qa["verdict"](row)["failures"])

    def test_strict_speech_accepts_unbroken_actual_cadence(self):
        self.assertTrue(qa["speech_verdict"](speech())["passed"])

    def test_old_six_second_tolerance_rejected(self):
        row = speech()
        row["output"]["phraseSeconds"][7:] = [v + .5 for v in row["output"]["phraseSeconds"][7:]]
        self.assertIn("output:cadence", qa["speech_verdict"](row)["failures"])

    def test_missing_word_or_microphone_break_rejected(self):
        for side in ("output", "microphone"):
            row = speech()
            row[side]["completeInterior"] -= 1
            self.assertFalse(qa["speech_verdict"](row)["passed"])

    def test_order_and_empty_pcm_cannot_pass(self):
        row = speech()
        row["output"]["sequenceBreaks"] = 1
        self.assertFalse(qa["speech_verdict"](row)["passed"])
        self.assertFalse(qa["speech_verdict"]({})["passed"])

    def test_fps_is_not_a_ten_fps_ceiling(self):
        row = report()
        row["phases"]["free"]["visibleFps"] = 59.9
        self.assertTrue(qa["verdict"](row)["passed"])
        row["phases"]["restored"]["visibleFps"] = 9.99
        self.assertFalse(qa["verdict"](row)["passed"])

    def test_good_average_does_not_hide_long_pause(self):
        row = report()
        row["phases"]["free"]["video"]["maxFrameGapMs"] = 251
        self.assertIn("free:smoothness", qa["verdict"](row)["failures"])

    def test_bad_measurement_cannot_reuse_previous_pass(self):
        row = report()
        row["phases"]["restored"]["observationComplete"] = False
        self.assertIn("restored:observer", qa["verdict"](row)["failures"])

    def test_adaptation_and_return_both_required(self):
        row = report()
        row["phases"]["limited"]["samples"] = [{"height": 720}] * 10
        self.assertIn("adaptation:no-reduction", qa["verdict"](row)["failures"])
        row = report()
        row["phases"]["restored"]["samples"] = [{"height": 540}] * 10
        self.assertIn("adaptation:not-restored", qa["verdict"](row)["failures"])

    def test_cross_direction_and_outage_are_required(self):
        a, b = report(), report()
        self.assertTrue(qa["compare_endpoints"](a, b)["passed"])
        b["phases"]["free"]["speech"]["output"]["phraseSequence"][7] = 9
        self.assertFalse(qa["compare_endpoints"](a, b)["passed"])
        b = report()
        b["outage"]["recoveryVerdict"]["passed"] = False
        self.assertFalse(qa["compare_endpoints"](a, b)["passed"])

    def test_missing_or_failed_cleanup_blocks_cross_acceptance(self):
        for side in (0, 1):
            for field in ("passed", "completed", "mediaCleanup"):
                pair = [report(), report()]
                pair[side].pop(field)
                self.assertFalse(qa["compare_endpoints"](*pair)["passed"], (side, field))
            pair = [report(), report()]
            pair[side]["mediaCleanup"]["passed"] = False
            self.assertFalse(qa["compare_endpoints"](*pair)["passed"])
        for value in (None, False):
            pair = [report(), report()]
            pair[1]["cameraFixtureCleanup"] = value
            self.assertFalse(qa["compare_endpoints"](*pair)["passed"])

    def test_main_fails_after_camera_or_media_cleanup_and_saves_report(self):
        for camera_code, remove_media, expected in ((0, False, True), (1, False, False), (0, True, False)):
            saved = []
            class Camera:
                stdin = types.SimpleNamespace(close=lambda: None)
                stdout = types.SimpleNamespace(readline=lambda: "ready")
                def wait(self, timeout): return camera_code
            def call(cfg, ignored):
                cfg["duplex_report"].update(report())
                if remove_media: cfg["duplex_report"].pop("mediaCleanup")
            fake_subprocess = types.SimpleNamespace(Popen=lambda *a, **k: Camera(), PIPE=subprocess.PIPE,
                TimeoutExpired=subprocess.TimeoutExpired, SubprocessError=subprocess.SubprocessError)
            with patch.dict(scope, verify_install=lambda: {},
                    dependencies=lambda: ({}, {}, {"call": call}), guest_driver_tree=lambda guest: nullcontext(),
                    subprocess=fake_subprocess, persist=lambda value: saved.append(copy.deepcopy(value))):
                with patch.object(scope["sys"], "argv", ["duplex", "call"]), patch.dict(scope["os"].environ, QA_TRANSFER="{}"):
                    if expected: qa["main"]()
                    else:
                        with self.assertRaises(SystemExit) as caught: qa["main"]()
                        self.assertEqual(caught.exception.code, 1)
            self.assertEqual(saved[-1]["passed"], expected)
            self.assertEqual(saved[-1]["cameraFixtureCleanup"], camera_code == 0)

    def test_identity_source_hook_is_exact_and_compilable(self):
        source = Path(__file__).with_name("ubuntu-identity-guest.py").read_text(encoding="utf-8")
        patched = qa["instrument_identity"](source)
        compile(patched, "identity-qa", "exec")
        with self.assertRaises(RuntimeError): qa["instrument_identity"](patched)

    def test_partial_host_report_survives_failure(self):
        endpoint = types.SimpleNamespace(cmd=lambda *a, **k: None)
        def stop(ui, data): data["mediaCleanup"] = {"passed": True}
        with patch.dict(scope, shutdown_media=stop):
            result = qa["host"](endpoint, lambda *a: None,
                lambda *a: (_ for _ in ()).throw(RuntimeError("secret marker must not escape")), lambda *a: None)
        self.assertIs(result, endpoint.duplex_report)
        self.assertFalse(result["completed"])
        self.assertNotIn("secret marker", json.dumps(result))

    def test_failed_phase_is_saved_and_later_stages_still_run(self):
        data = qa["new_report"]("github-ubuntu")
        exchanges, phases, saved = [], [], []
        base = report()
        def exchange(cfg, name, value=None): exchanges.append(name); return True
        def ui(op, **kwargs):
            if op == "av_duplex_speech": return speech(240)
            return True
        @contextmanager
        def controller():
            yield lambda rates: nullcontext()
        def sample(ui, phase, original):
            phases.append(phase)
            row = copy.deepcopy(base["phases"][phase])
            if phase == "free": row["speechVerdict"]["passed"] = False
            return row
        av = {"bandwidth_control": controller, "voice_octets": lambda: nullcontext(lambda: [1000, 1000]),
              "wire_counts": lambda: [10000, 10000]}
        with patch.dict(scope, dependencies=lambda: ({}, av, {"exchange": exchange}), prepare=lambda ui: None,
                identity=lambda ui: ("local-only", 1), begin_camera=lambda ui: None, phase_sample=sample,
                outage_sample=lambda *a, **k: {"recoveryVerdict": {"passed": True}},
                persist=lambda report: saved.append(copy.deepcopy(report)), shutdown_media=lambda *a: None):
            with self.assertRaises(RuntimeError): qa["runner"](ui, {"duplex_report": data})
        self.assertEqual(phases, list(qa["PHASES"]))
        self.assertIn("avDonerecovery", exchanges)
        self.assertTrue(saved[-1]["completed"])
        self.assertFalse(saved[-1]["sweepVerdict"]["passed"])

    def test_reject_other_archive_before_download(self):
        with patch.dict(qa["install"].__globals__["os"].environ,
                GITHUB_ACTIONS="true", RUNNER_ENVIRONMENT="github-hosted"):
            with self.assertRaises(RuntimeError): qa["install"]({"digest": "0" * 64})


class FinishAndCleanupTests(unittest.TestCase):
    class Clock:
        now = 0
        def monotonic(self): return self.now
        def time(self): return 1000 + self.now
        def sleep(self, seconds): self.now += max(0, seconds)

    def test_phase_waits_for_last_raf_without_counting_past_fixed_window(self):
        clock = self.Clock()
        polls = []
        def ui(op, **kwargs):
            if op == "duplex_counter_start": return True
            if op == "hd_stages": return dict.fromkeys(("encoded", "sent", "acked", "received", "panel"), int(clock.now * 30))
            if op == "duplex_view":
                done = clock.now >= 1.04
                polls.append(clock.now)
                return {"complete": done, "error": False, "restored": done, "frames": min(30, int(clock.now * 30)),
                        "width": 1280, "height": 720, "level": 0}
            raise AssertionError(op)
        with patch.dict(scope, time=clock, safe_changes=lambda ui: []):
            result = qa["capture_window"](ui, 1)
        self.assertTrue(result["observationComplete"])
        self.assertEqual(result["video"]["frames"], 30)
        self.assertEqual(result["seconds"], 1)
        self.assertGreaterEqual(result["counterFinishWaitSeconds"], .04)
        self.assertLess(result["counterFinishWaitSeconds"], .1)
        self.assertIn(1, polls)

    def test_never_completed_observer_times_out_without_forging_pass(self):
        clock = self.Clock()
        with patch.dict(scope, time=clock):
            view, elapsed = qa["await_counter_finish"](lambda op: {"complete": False, "error": False}, .1)
        self.assertFalse(view["complete"])
        self.assertGreaterEqual(elapsed, .1)
        self.assertLess(elapsed, .15)

    def test_already_inactive_camera_is_verified_without_missing_button_click(self):
        calls = []
        def ui(op, **kwargs):
            calls.append(op)
            if op == "duplex_camera_state": return {"inactiveVerified": True, "stopButtons": 0, **native_inactive()}
            if op == "av_stop": return True
            raise AssertionError("Should not click an absent camera button")
        value = report()
        qa["shutdown_media"](ui, value)
        self.assertTrue(value["mediaCleanup"]["passed"])
        self.assertNotIn("hd_camera", calls)
        self.assertEqual(calls.count("duplex_camera_state"), 2)
        self.assertIn("av_stop", calls)

    def test_active_camera_stop_requires_positive_readback(self):
        for remains_active in (False, True):
            clock = self.Clock()
            stopped = False
            calls = []
            def ui(op, **kwargs):
                nonlocal stopped
                calls.append(op)
                if op == "duplex_camera_state":
                    inactive = stopped and not remains_active
                    return {"inactiveVerified": inactive, "stopButtons": 0 if inactive else 1, **native_inactive()}
                if op == "hd_camera": stopped = True
                return True
            value = report()
            with patch.dict(scope, time=clock): qa["shutdown_media"](ui, value)
            self.assertEqual(value["mediaCleanup"]["passed"], not remains_active)
            self.assertEqual(calls.count("hd_camera"), 1)
            self.assertIn("av_stop", calls)

    def test_unknown_camera_state_or_read_error_is_not_silently_accepted(self):
        for unavailable in (False, True):
            calls = []
            def ui(op, **kwargs):
                calls.append(op)
                if op == "duplex_camera_state":
                    if unavailable: raise RuntimeError("state unavailable")
                    return {"inactiveVerified": False, "stopButtons": 0}
                return True
            value = report()
            qa["shutdown_media"](ui, value)
            self.assertFalse(value["mediaCleanup"]["passed"])
            self.assertFalse(value["passed"])
            self.assertEqual(value["mediaCleanup"]["failedCommands"], ["hd_camera"])
            self.assertIn("av_stop", calls)



class StageDiagnosticTests(unittest.TestCase):
    # Явный контракт, не копия константы измерителя: новые поля обязаны попасть
    # в настоящий capture_window, а затем пережить сохранение JSON.
    counters = (
        "reserveSamples", "reserveTotalMs", "reserveLow", "reserveHealthy",
        "creditMs", "voiceWindowMs", "frameWaitMs", "byteWaitMs", "picturePaceMs", "voiceWaitMs", "pacedMs",
        "receiveVoiceHoldMs", "receivePanelHoldMs", "receiveRateHoldMs", "panelWaits", "panelEarlyAcks",
        "lowReserveFrames",
    )

    def capture(self, before, after, changes=()):
        clock = FinishAndCleanupTests.Clock()
        stages = iter((before, after))
        calls = []
        def ui(op, **kwargs):
            calls.append(op)
            if op == "duplex_counter_start": return True
            if op == "hd_stages": return next(stages)
            if op == "hd_changes": return list(changes)
            if op == "duplex_view":
                done = clock.now >= 1
                return {"complete": done, "error": False, "restored": done,
                        "frames": min(30, int(clock.now * 30)), "width": 1280, "height": 720, "level": 0}
            raise AssertionError(op)
        with patch.dict(scope, time=clock):
            result = qa["capture_window"](ui, 1)
        self.assertEqual(calls.count("hd_stages"), 2)
        self.assertNotIn("duplex_trace", calls)
        self.assertTrue(result["observationComplete"])
        return json.loads(json.dumps(result, allow_nan=False))

    def test_existing_pressure_counters_survive_actual_phase_and_json(self):
        expected = {key: i + 1 for i, key in enumerate(self.counters)}
        expected.update(encoded=30, sent=29, acked=28, received=27, panel=26,
                        sentBytes=2000, roundTripMs=3000, receivePayloadMs=17)
        before = {key: 100 for key in expected}
        after = {key: 100 + delta for key, delta in expected.items()}
        result = self.capture(before, after)
        self.assertEqual(result["stageCounts"], expected)
        self.assertEqual(result["visibleFps"], 30)
        self.assertEqual(result["seconds"], 1)

    def test_probe_credit_voice_are_preserved_with_existing_quality_reasons(self):
        values = ["trackQ.3.probe", "trackQ.4.credit", "trackQ.4.voice", "trackQ.2.device",
                  "trackQ.1.queue", "trackQ.2.delivery", "trackQ.1.recover", "trackQ.0.start", "trackQ.1.network"]
        result = self.capture({}, {}, values)
        self.assertEqual(result["qualityChanges"], values)

    def test_private_unknown_or_non_string_quality_diagnostics_do_not_escape(self):
        private = "secret-invitation.onion/token"
        values = ["trackQ.3.probe", "trackQ.1.unknown", "trackQ.4.voice." + private,
                  "trackQ.4.voice\n" + private, private, None, 1, {"profile": private},
                  "trackQ.4.voicе", "trackQ.1.voice\n"]  # Кириллическая е не входит в перечисление.
        result = self.capture({}, {}, values)
        self.assertEqual(result["qualityChanges"], ["trackQ.3.probe"])
        self.assertNotIn(private, json.dumps(result))

    def test_unknown_counter_names_and_private_values_do_not_escape(self):
        private = "secret-invitation.onion/token"
        result = self.capture({"creditMs": 5, "voiceWaitMs": private, private: 0, "url": 0},
                              {"creditMs": 12, "voiceWaitMs": private, private: 100, "url": 1})
        self.assertEqual(result["stageCounts"], {"creditMs": 7})
        self.assertNotIn(private, json.dumps(result))
        self.assertNotIn("url", result["stageCounts"])

    def test_only_exact_nonnegative_monotonic_json_integers_are_kept(self):
        invalid = ((0, True), (False, 1), (0, 1.0), (0, float("nan")),
                   (0, float("inf")), (0, "1"), (-1, 1), (9, 8), (0, 2**53))
        for before, after in invalid:
            with self.subTest(before=before, after=after):
                self.assertEqual(self.capture({"reserveTotalMs": before},
                                             {"reserveTotalMs": after})["stageCounts"], {})
        result = self.capture({"reserveTotalMs": 2**53-2, "creditMs": 8},
                              {"reserveTotalMs": 2**53-1, "creditMs": 8})
        self.assertEqual(result["stageCounts"], {"reserveTotalMs": 1, "creditMs": 0})

    def test_missing_or_reset_counter_is_not_forged_as_zero(self):
        result = self.capture({"creditMs": 20, "frameWaitMs": 9, "byteWaitMs": 5},
                              {"frameWaitMs": 2, "byteWaitMs": 8, "reserveLow": 100})
        self.assertEqual(result["stageCounts"], {"byteWaitMs": 3})


class TraceDiagnosticTests(unittest.TestCase):
    def test_trace_disabled_does_not_instrument_environment_or_call_ui(self):
        source = Path(__file__).with_name("ubuntu-identity-guest.py").read_text(encoding="utf8")
        data = qa["new_report"]("node1")
        with patch.dict(scope, TRACE_DIAGNOSTICS=False):
            disabled = qa["instrument_identity"](source)
            qa["trace_checkpoint"](lambda *a, **k: self.fail("Disabled trace called UI"), data, "final", export=True)
            with self.assertRaises(RuntimeError): qa["panel_command"](None, "duplex_trace", {"tag": "final"})
        self.assertNotIn('os.environ["ALTNET_AIR_TRACE"]', disabled)
        self.assertNotIn("audioTrace", data)
        compile(disabled, "trace-disabled-identity", "exec")
        with patch.dict(scope, TRACE_DIAGNOSTICS=True):
            enabled = qa["instrument_identity"](source)
        self.assertEqual(enabled.count('os.environ["ALTNET_AIR_TRACE"] = "1"'), 1)
        self.assertEqual(enabled.replace('\n    os.environ["ALTNET_AIR_TRACE"] = "1"', ""), disabled)
        compile(enabled, "trace-enabled-identity", "exec")

    def test_failed_checkpoint_contains_only_failure_class(self):
        data = qa["new_report"]("node1")
        secret = "private-onion-invitation-token"
        with patch.dict(scope, TRACE_DIAGNOSTICS=True):
            qa["trace_checkpoint"](lambda *a, **k: (_ for _ in ()).throw(RuntimeError(secret)), data, "limited")
        self.assertEqual(data["audioTrace"], [{"tag": "limited", "failureType": "RuntimeError", "complete": False}])
        self.assertNotIn(secret, json.dumps(data))

    def test_checkpoint_summary_does_not_persist_private_directory(self):
        data = qa["new_report"]("node1")
        summary = {"complete": False, "copied": 2, "rawMediaCollected": False}
        with patch.dict(scope, TRACE_DIAGNOSTICS=True):
            qa["trace_checkpoint"](lambda *a, **k: {"summary": summary,
                "privateDirectory": "/private/test-profile/secret-name"}, data, "free")
        self.assertEqual(data["audioTrace"], [{"tag": "free", "summary": summary}])
        self.assertNotIn("secret-name", json.dumps(data))

    def test_host_trace_interruption_cannot_skip_media_shutdown(self):
        for failure in (RuntimeError, KeyboardInterrupt):
            calls = []
            endpoint = types.SimpleNamespace(cmd=lambda *a, **k: None)
            def checkpoint(*a, **k): raise failure("must-not-be-exported")
            def stop(ui, data):
                calls.append("shutdown")
                data["mediaCleanup"] = {"passed": True}
            with patch.dict(scope, trace_checkpoint=checkpoint, shutdown_media=stop):
                with self.assertRaises(failure):
                    qa["host"](endpoint, lambda *a: None,
                               lambda *a: (_ for _ in ()).throw(ValueError("call failed")), lambda *a: None)
            self.assertEqual(calls, ["shutdown"])
            self.assertEqual(endpoint.duplex_report["failureType"], "ValueError")
            self.assertTrue(endpoint.duplex_report["mediaCleanup"]["passed"])
            self.assertNotIn("must-not-be-exported", json.dumps(endpoint.duplex_report))

    def test_runner_trace_failure_retains_all_phases_and_cleanup(self):
        for failure in (RuntimeError, KeyboardInterrupt):
            data, saved, operations = qa["new_report"]("github-ubuntu"), [], []
            base = report()
            def ui(op, **kwargs):
                operations.append(op)
                if op == "duplex_trace":
                    # KeyboardInterrupt только на final: обе ветки проходили один и тот же звонок.
                    if failure is RuntimeError or kwargs["tag"] == "final":
                        raise failure("secret-trace-identity")
                    return {"summary": {"complete": True}, "privateDirectory": "/private/not-exported"}
                if op == "av_duplex_speech": return speech(240)
                if op == "duplex_camera_state": return {"inactiveVerified": True, "stopButtons": 0, **native_inactive()}
                return True
            @contextmanager
            def controller(): yield lambda rates: nullcontext()
            av = {"bandwidth_control": controller, "voice_octets": lambda: nullcontext(lambda: [1000,1000]),
                  "wire_counts": lambda: [10000,10000]}
            with patch.dict(scope, TRACE_DIAGNOSTICS=True,
                    dependencies=lambda: ({}, av, {"exchange": lambda *a, **k: True}),
                    prepare=lambda ui: {"gestureRejected": True, "nativeInactive": True},
                    identity=lambda ui: ("local-room",1,()), begin_camera=lambda ui: None,
                    phase_sample=lambda ui, phase, original: copy.deepcopy(base["phases"][phase]),
                    outage_sample=lambda *a, **k: {"recoveryVerdict": {"passed": True}},
                    persist=lambda value: saved.append(copy.deepcopy(value))):
                if failure is KeyboardInterrupt:
                    with self.assertRaises(KeyboardInterrupt): qa["runner"](ui, {"duplex_report": data})
                else:
                    qa["runner"](ui, {"duplex_report": data})
            self.assertEqual(list(data["phases"]), list(qa["PHASES"]))
            self.assertTrue(data["completed"])
            self.assertTrue(data["mediaCleanup"]["passed"])
            self.assertIn("av_stop", operations)
            self.assertEqual(saved[-1], data)
            self.assertNotIn("secret-trace-identity", json.dumps(data))
            if failure is RuntimeError:
                self.assertEqual([r["tag"] for r in data["audioTrace"]], [*qa["PHASES"], "final"])
                self.assertTrue(all(r["complete"] is False for r in data["audioTrace"]))

    def test_probe_executes_open_without_activation_and_validates_actual_inactive_snapshot(self):
        snippets = []
        panel = types.SimpleNamespace(b=types.SimpleNamespace(panel=lambda text: snippets.append(text)))
        qa["panel_command"](panel, "duplex_consent_probe", {})
        harness = r"""
const assert=require('node:assert/strict');let text='';
process.stdin.setEncoding('utf8');process.stdin.on('data',v=>text+=v);process.stdin.on('end',async()=>{
const AsyncFunction=Object.getPrototypeOf(async function(){}).constructor;
for(const mode of ['secure','bypass','native-error']){
 const calls=[];let active=false;
 const win={altNetVoice:{air:async(op,json)=>{
  const args=JSON.parse(json);calls.push({op,args});
  if(op==='airPoll')return {room:'private-fixture-room'};
  if(op==='airTrackOpen'){
   assert.equal(args.native,true);assert.equal(args.resume,true);assert.equal(args.asyncOpen,true);
   assert.equal(args.source,'camera');assert.equal(args.format,'720p30');
   if(mode==='secure')throw Error('Trusted gesture required');
   if(mode==='native-error')return {airError:'unavailable'};
   active=true;return {id:'control'};
  }
  if(op==='airTrackPoll'){
   // Этот контракт совпадает с Tracks.snapshot: пропущенный formats отвергается.
   if(!Array.isArray(args.formats))return {airError:'Missing formats'};
   return {local:active?{id:'control'}:null,pending:false,reconnecting:null};
  }
  if(op==='airTrackStop'){assert.equal(args.cancelPending,true);active=false;return null;}
  throw Error('Unexpected operation');
 }}};
 const result=await new AsyncFunction('win',text)(win);
 assert.equal(result.gestureRejected,mode==='secure');
 assert.equal(result.nativeInactive,mode!=='bypass');
 assert.equal(calls.filter(r=>r.op==='airTrackOpen').length,1);
 assert.equal(calls.filter(r=>r.op==='airTrackStop').length,mode==='secure'?0:1);
 assert.equal(active,false);
}
process.stdout.write(JSON.stringify({passed:3}));
}).on('error',()=>process.exit(1));
"""
        result = subprocess.run(["node", "-e", harness], input=snippets[0],
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"passed": 3})

    def test_collector_rejects_non_numeric_private_payload(self):
        collector = runpy.run_path(str(Path(__file__).with_name("air-audio-trace-collect.py")))
        ready = {"schema":"altnet-audio-trace-ready-v1", "pid":7, "role":"transport", "originNs":1, "epochNs":2}
        self.assertEqual(collector["validate"]("audio-trace-transport-7.ready.json", ready), ready)
        for extra in ({"url":"secret"}, {"pcm":[1,2]}, {"invite":"secret"}):
            with self.assertRaises(ValueError):
                collector["validate"]("audio-trace-transport-7.ready.json", {**ready, **extra})

    def test_final_export_is_bounded_and_rejects_unsafe_entries(self):
        # Только RAM-модель файловой системы: выполняется настоящий export-код, без chmod на Windows.
        for case in ("valid", "foreign-name", "symlink", "hardlink", "foreign-owner", "oversize", "foreign-directory", "too-many"):
            with self.subTest(case=case):
                copies, modes = [], []
                files = ["audio-trace-player-7.ready.json", "collection.json"]
                if case == "foreign-name": files[1] = "synthetic-audio.pcm"
                if case == "too-many": files = [f"audio-trace-player-7.{i:04d}.json" for i in range(258)]
                class FakePath:
                    def __init__(self, value): self.value = str(value).replace('\\', '/')
                    @property
                    def name(self): return self.value.rsplit('/',1)[-1]
                    @property
                    def parent(self): return FakePath(self.value.rsplit('/',1)[0])
                    def __truediv__(self, child): return FakePath(self.value+'/'+str(child))
                    def __str__(self): return self.value
                    def resolve(self): return self
                    def exists(self): return False
                    def is_absolute(self): return self.value.startswith('/')
                    def is_symlink(self): return False
                    def mkdir(self, mode): modes.append(mode)
                    def iterdir(self): return [self/name for name in files]
                    def lstat(self):
                        directory = self.value == '/owned/source'
                        mode = stat.S_IFDIR | 0o700 if directory else stat.S_IFREG | 0o600
                        owner, links, size = 7, 1, 123
                        if directory and case == "foreign-directory": mode=stat.S_IFDIR|0o755
                        if not directory:
                            if case == "symlink": mode=stat.S_IFLNK|0o777
                            if case == "hardlink": links=2
                            if case == "foreign-owner": owner=8
                            if case == "oversize": size=2*1024*1024+1
                        return types.SimpleNamespace(st_mode=mode, st_uid=owner, st_nlink=links, st_size=size)
                data=qa["new_report"]("github-ubuntu")
                with patch.dict(scope, TRACE_DIAGNOSTICS=True, Path=FakePath), \
                        patch.object(scope["os"], "geteuid", return_value=7, create=True), \
                        patch.object(scope["os"], "chmod", side_effect=lambda *a: None), \
                        patch.object(scope["shutil"], "copyfile", side_effect=lambda a,b: copies.append((str(a),str(b)))), \
                        patch.dict(scope["os"].environ, ALTNET_QA_RESULT='/owned/result/duplex.json'):
                    qa["trace_checkpoint"](lambda *a, **k: {"summary":{"complete":True},
                        "privateDirectory":"/owned/source"}, data, "final", export=True)
                if case == "valid":
                    self.assertEqual(data["numericTraceExport"]["files"],2)
                    self.assertEqual(data["numericTraceExport"]["bytes"],246)
                    self.assertEqual(len(copies),2)
                    self.assertEqual(modes,[0o700])
                else:
                    self.assertNotIn("numericTraceExport",data)
                    self.assertFalse(data["audioTrace"][-1]["complete"])
                self.assertNotIn('/owned/source',json.dumps(data))


class PresentedCounterTests(unittest.TestCase):
    def test_real_counter_callbacks_and_owned_restoration(self):
        harness = r"""
const assert=require('node:assert/strict');
let text='';process.stdin.setEncoding('utf8');process.stdin.on('data',v=>text+=v);process.stdin.on('end',()=>{
function fixture(allowMissing=false){
 let ms=100, rafs=[], canvas;
 const original=function(){};
 function makeCanvas(){return {width:1280,height:720,dataset:{},ctx:{drawImage:original},getContext(){return this.ctx}};}
 canvas=makeCanvas();
 let stage={dataset:{qaCounterComplete:'true',qaCounterRestored:'true',qaMotionVerified:'true'},isConnected:true,
   querySelector(){return canvas}};
 const current=()=>stage;
 class VideoFrame{constructor(t){this.timestamp=t;this.codedWidth=1280;this.codedHeight=720;}}
 const win={VideoFrame,performance:{now:()=>ms},cancelAnimationFrame(){},requestAnimationFrame(fn){rafs.push(fn);return rafs.length},
   document:{hidden:false,querySelector:()=>stage,createElement:()=>({getContext:()=>({drawImage(){},getImageData(){return {data:new Uint8Array(32*18*4)}}})})}};
 const Cu={exportFunction:f=>f,unwaiveXrays:f=>f},ChromeUtils={now:()=>ms+=.0001};
 new Function('win','Cu','ChromeUtils','args',text)(win,Cu,ChromeUtils,[1,allowMissing]);
 return {win,original,VideoFrame,current,
  draw(t){canvas.ctx.drawImage(new VideoFrame(t))},
  ctx(){return canvas.ctx},
  tick(delta){ms+=delta;const pending=rafs;rafs=[];pending.forEach(fn=>fn())},
  remove(){canvas=null},
  remount(){stage.isConnected=false;canvas=makeCanvas();stage={dataset:{},isConnected:true,querySelector(){return canvas}};}
 };
}
{
 const f=fixture();
 assert.equal(f.current().dataset.qaCounterComplete,'false');
 assert.equal(f.current().dataset.qaCounterRestored,'false');
 assert.equal(f.current().dataset.qaMotionVerified,'false');
 f.draw(1000);f.tick(33);f.draw(2000);f.draw(3000);f.tick(33);
 assert.equal(Number(f.current().dataset.qaFrames),2);
 f.tick(1000);
 const d=f.current().dataset;
 assert.equal(Number(d.qaDraws),3);assert.equal(Number(d.qaCoalesced),1);
 assert.equal(d.qaCounterComplete,'true');assert.equal(d.qaCounterRestored,'true');
 assert.equal(f.ctx().drawImage,f.original);assert(Number(d.qaMaxFrameGap)>900);
}
{
 const f=fixture(),foreign=()=>{};f.ctx().drawImage=foreign;f.tick(1100);
 assert.equal(f.current().dataset.qaCounterRestored,'false');assert.equal(f.ctx().drawImage,foreign);
}
{
 const f=fixture(true);f.draw(5000);f.tick(33);f.remove();f.tick(100);f.remount();f.tick(33);
 f.draw(1000);f.tick(33);f.tick(1000);
 assert.equal(f.current().dataset.qaCounterComplete,'true');assert.equal(f.current().dataset.qaCounterRestored,'true');
 assert.equal(Number(f.current().dataset.qaFrames),2);
}
process.stdout.write(JSON.stringify({passed:3}));
});
"""
        result = subprocess.run(["node", "-e", harness], input=qa["PRESENTED_COUNTER"],
                                text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"passed": 3})


class BandwidthContextFixture:
    def __init__(self, enter=None, exit=None, failure=None, enter_failure=None):
        self.enter_value, self.exit_value = enter, exit
        self.failure, self.enter_failure = failure, enter_failure
        self.calls = []
    def __enter__(self):
        self.calls.append('enter')
        if self.enter_failure: raise self.enter_failure
        return self.enter_value
    def __exit__(self, *args):
        self.calls.append(args)
        if self.failure: raise self.failure
        return self.exit_value

class BandwidthObservationTests(unittest.TestCase):
    def setUp(self):
        current = [100]
        def mono():
            current[0] += 1
            return current[0]
        clock = types.SimpleNamespace(monotonic_ns=mono, time_ns=lambda: 1000000+current[0])
        swap = patch.dict(scope, time=clock)
        swap.start()
        self.addCleanup(swap.stop)

    def test_normal_values_and_exact_context_call_order(self):
        token = object(); manager = BandwidthContextFixture(enter=token); report = {}
        with qa["ObservedBandwidth"](manager, report) as value:
            self.assertIs(value, token)
            self.assertEqual(manager.calls, ['enter'])
        self.assertEqual(manager.calls, ['enter', (None, None, None)])
        self.assertEqual([x[0] for x in report['bandwidthTimeline']['events']], [1, 2, 3, 4])
        self.assertEqual([x[4] for x in report['bandwidthTimeline']['events']], [0, 1, 0, 1])
        self.assertTrue(all(x[3] >= x[1] and x[6] >= x[3]-x[1] for x in report['bandwidthTimeline']['events']))

    def test_body_exception_identity_and_traceback_forwarded(self):
        error = RuntimeError('synthetic'); manager = BandwidthContextFixture(); report = {}
        with self.assertRaises(RuntimeError) as caught:
            with qa["ObservedBandwidth"](manager, report): raise error
        self.assertIs(caught.exception, error)
        kind, value, tb = manager.calls[-1]
        self.assertIs(kind, RuntimeError); self.assertIs(value, error); self.assertIsNotNone(tb)
        self.assertEqual(report['bandwidthTimeline']['events'][-1][4:6], [1, 1])

    def test_existing_suppression_and_exit_return_identity_preserved(self):
        marker = object(); manager = BandwidthContextFixture(exit=marker); report = {}; wrap = qa["ObservedBandwidth"](manager, report)
        self.assertIs(wrap.__exit__(None, None, None), marker)
        with qa["ObservedBandwidth"](BandwidthContextFixture(exit=True), {}): raise ValueError('synthetic')

    def test_enter_failure_does_not_invent_exit(self):
        error = RuntimeError('synthetic'); manager = BandwidthContextFixture(enter_failure=error); report = {}
        with self.assertRaises(RuntimeError) as caught:
            with qa["ObservedBandwidth"](manager, report): self.fail('body entered')
        self.assertIs(caught.exception, error); self.assertEqual(manager.calls, ['enter'])
        self.assertEqual([x[0] for x in report['bandwidthTimeline']['events']], [1, 2])
        self.assertEqual(report['bandwidthTimeline']['events'][-1][4], -1)

    def test_exit_failure_identity_and_original_body_args_preserved(self):
        error = RuntimeError('synthetic'); manager = BandwidthContextFixture(failure=error); report = {}
        with self.assertRaises(RuntimeError) as caught:
            with qa["ObservedBandwidth"](manager, report): pass
        self.assertIs(caught.exception, error)
        self.assertEqual(report['bandwidthTimeline']['events'][-1][4], -1)

    def test_bounded_numeric_only_no_exception_text(self):
        report = {}; wrap = qa["ObservedBandwidth"](BandwidthContextFixture(), report)
        for _ in range(10): wrap.mark(1)
        timeline = report['bandwidthTimeline']
        self.assertEqual(len(timeline['events']), 8); self.assertEqual(timeline['dropped'], 2)
        self.assertTrue(all(type(v) is int for row in timeline['events'] for v in row))


class CameraRecoveryCleanupTests(unittest.TestCase):
    class Clock:
        def __init__(self): self.now=0.
        def monotonic(self): return self.now
        def sleep(self,delay): self.now+=delay

    def test_pending_recovery_is_explicitly_cancelled_then_native_readback_is_required(self):
        calls=[];cancelled=False
        def ui(op,**kwargs):
            nonlocal cancelled
            calls.append((op,kwargs))
            if op=='duplex_camera_state':
                return {'inactiveVerified':cancelled,'stopButtons':0,
                        'cancelRecoveryButtons':0 if cancelled else 1,
                        **(native_inactive() if cancelled else {'nativeControlPresent':True})}
            if op=='duplex_camera_cancel_recovery':cancelled=True;return True
            if op=='av_stop':return True
            raise AssertionError('The ordinary missing stop control must not be clicked')
        result=report();qa['shutdown_media'](ui,result)
        self.assertTrue(result['mediaCleanup']['passed'])
        self.assertEqual([op for op,_ in calls],['duplex_camera_state','duplex_camera_cancel_recovery','duplex_camera_state','av_stop'])
        self.assertEqual(calls[2][1],{'verifyNative':True})

    def test_stale_handler_cannot_pass_even_after_ui_clears_and_capture_is_zero(self):
        for field in ('nativeControlPresent','nativeLocalActive','nativePending','nativeReconnecting','nativeReadbackComplete'):
            with self.subTest(field=field):
                calls=[];clock=self.Clock()
                def ui(op,**kwargs):
                    calls.append(op)
                    if op=='duplex_camera_state':
                        state={'inactiveVerified':True,'stopButtons':0,**native_inactive()}
                        state[field]=False if field=='nativeReadbackComplete' else True
                        return state
                    return True
                result=report()
                with patch.dict(scope,time=clock):qa['shutdown_media'](ui,result)
                self.assertFalse(result['mediaCleanup']['passed'])
                self.assertIn('av_stop',calls)
                self.assertLess(clock.now,3.2)

    def test_shared_or_ambiguous_stop_controls_are_not_clicked(self):
        for ordinary,recovery in ((1,1),(0,2),(2,0),(0,0)):
            calls=[]
            def ui(op,**kwargs):
                calls.append(op)
                if op=='duplex_camera_state':return {'inactiveVerified':False,'stopButtons':ordinary,'cancelRecoveryButtons':recovery}
                return True
            result=report();qa['shutdown_media'](ui,result)
            self.assertFalse(result['mediaCleanup']['passed'])
            self.assertEqual(calls,['duplex_camera_state','av_stop'])

    def test_actual_cancel_command_uses_existing_trusted_click_after_fresh_ownership_check(self):
        calls=[]
        bridge=types.SimpleNamespace(panel=lambda script:{'stages':1,'cancel':1,'stop':0,'screen':0})
        panel=types.SimpleNamespace(b=bridge)
        self.assertTrue(qa['panel_command'](panel,'duplex_camera_cancel_recovery',{},lambda *args:calls.append(args)))
        self.assertEqual(calls,[(bridge,'button','Отменить восстановление HD-камеры')])
        for state in ({'stages':1,'cancel':0,'stop':1,'screen':0},
                      {'stages':2,'cancel':1,'stop':0,'screen':0},
                      {'stages':1,'cancel':1,'stop':0,'screen':1}):
            calls.clear();bridge.panel=lambda script:state
            with self.assertRaises(RuntimeError):qa['panel_command'](panel,'duplex_camera_cancel_recovery',{},lambda *args:calls.append(args))
            self.assertEqual(calls,[])

    def state(self,*,workers=0,native=None,inspection=True,cancel=0):
        base={'stagePresent':True,'hasLocalLevel':False,'startButtons':1,'stopButtons':0,
              'cancelRecoveryButtons':cancel,'screenStopButtons':0}
        scripts=[]
        def panel(script):
            scripts.append(script)
            return base.copy() if len(scripts)==1 else (native or native_inactive()).copy()
        class File:
            def __init__(self,name):self.name=name
            def read_bytes(self):
                if not inspection:raise PermissionError()
                return (b'/usr/bin/python3\0/opt/altnet-browser/Browser/altnet-linux/air_capture.py\0' if self.name=='cmdline'
                        else b'PULSE_SERVER=unix:/private-fixture/pulse\0')
        class Process:
            def __truediv__(self,name):return File(name)
        class Proc:
            def glob(self,_):return [Process() for _ in range(max(workers,0) or (0 if inspection else 1))]
        context={'Path':lambda path:Proc(),'os':types.SimpleNamespace(environ={'PULSE_SERVER':'unix:/private-fixture/pulse'})}
        with patch.dict(scope,**context):
            result=qa['panel_command'](types.SimpleNamespace(b=types.SimpleNamespace(panel=panel)),
                                       'duplex_camera_state',{'verifyNative':True})
        return result,scripts

    def test_native_state_readback_does_not_itself_revoke_pending_consent(self):
        state,scripts=self.state()
        self.assertTrue(state['inactiveVerified'])
        self.assertIn("formats:['720p30']",scripts[1])
        self.assertNotIn('airTrackStop',scripts[1]);self.assertNotIn('formats:[]',scripts[1])
        self.assertNotIn('cancelPending',scripts[1])
        for field in ('nativeControlPresent','nativeLocalActive','nativePending','nativeReconnecting'):
            native=native_inactive();native[field]=True
            state,_=self.state(native=native)
            self.assertFalse(state['inactiveVerified'])

    def test_active_workers_unknown_native_or_process_inspection_cannot_pass(self):
        for change in ({'workers':1},{'inspection':False},{'cancel':1},
                       {'native':{'nativeReadbackComplete':False}},
                       {'native':{'nativeReadbackComplete':True}}):
            state,_=self.state(**change)
            self.assertFalse(state['inactiveVerified'])

    def test_instrumented_identity_passes_only_existing_trusted_tap(self):
        source=(Path(__file__).with_name('ubuntu-identity-guest.py')).read_text(encoding='utf-8')
        modified=qa['instrument_identity'](source)
        self.assertIn('["panel_command"](self, op, data, tap)',modified)
        self.assertNotIn('tap=None',modified)


class MissingCanvasBoundaryTests(unittest.TestCase):
    def test_actual_counter_initial_final_and_whole_window_gaps_remain_measured(self):
        harness = r"""
const assert=require('node:assert/strict');let text='';
process.stdin.setEncoding('utf8');process.stdin.on('data',v=>text+=v);process.stdin.on('end',()=>{
function fixture(initial=false, allow=true) {
 let ms=100, rafs=[], canvas=null, colour=0;
 const original=function(){};
 function makeCanvas(){return {width:1280,height:720,dataset:{},ctx:{drawImage:original},getContext(){return this.ctx}};}
 if(initial)canvas=makeCanvas();
 const stage={dataset:{},isConnected:true,querySelector:()=>canvas};
 class VideoFrame{constructor(t){this.timestamp=t;this.codedWidth=1280;this.codedHeight=720;}}
 const win={VideoFrame,performance:{now:()=>ms},cancelAnimationFrame(){},requestAnimationFrame(fn){rafs.push(fn);return rafs.length},
 document:{hidden:false,querySelector:()=>stage,createElement:()=>({getContext:()=>({drawImage(){},getImageData(){return {data:new Uint8Array(32*18*4).fill(++colour)}}})})}};
 const Cu={exportFunction:f=>f,unwaiveXrays:f=>f},ChromeUtils={now:()=>ms+=.0001};
 new Function('win','Cu','ChromeUtils','args',text)(win,Cu,ChromeUtils,[1,allow]);
 return {stage,original,ctx:()=>canvas&&canvas.ctx,draw(t){canvas.ctx.drawImage(new VideoFrame(t))},
   tick(delta){ms+=delta;const q=rafs;rafs=[];q.forEach(f=>f())},
   arrive(){canvas=makeCanvas()},remove(){canvas=null}};
}
assert.throws(()=>fixture(false,false),/No production video canvas/);
const results=[];
{
 const f=fixture(false,true); f.tick(350);f.arrive();f.tick(0);f.draw(1);f.tick(1);
 const first=JSON.parse(f.stage.dataset.qaWorstGaps)[0];
 assert(first.fromMs===0 && first.toMs>=350 && first.previousFrame===null);
 f.draw(2);f.tick(50);f.remove();f.tick(700);
 const d=f.stage.dataset,w=JSON.parse(d.qaWorstGaps);
 assert.equal(d.qaCounterComplete,'true');assert.equal(d.qaCounterRestored,'true');
 assert(Number(d.qaMaxFrameGap)>=598 && Number(d.qaMaxFrameGap)<=601);
 assert(w.some(r=>r.tail && r.toMs===1000 && r.gapMs>=598));
 assert.equal(Number(d.qaFrames),2);
 results.push({maxGap:Number(d.qaMaxFrameGap),frames:Number(d.qaFrames),complete:true});
}
{
 const f=fixture(false,true);f.tick(1001);const d=f.stage.dataset;
 assert.equal(d.qaCounterComplete,'true');assert.equal(d.qaCounterRestored,'true');
 assert.equal(d.qaMotionVerified,'false');assert.equal(Number(d.qaFrames),0);
 assert.equal(Number(d.qaMaxFrameGap),1000);
 results.push({maxGap:1000,frames:0,complete:true});
}
{
 const f=fixture(true,true);f.draw(1);f.tick(100);f.remove();f.tick(1001);
 const d=f.stage.dataset;assert.equal(d.qaCounterComplete,'true');
 assert(Number(d.qaMaxFrameGap)>899 && Number(d.qaMaxFrameGap)<901);
 results.push({maxGap:Number(d.qaMaxFrameGap),frames:Number(d.qaFrames),complete:true});
}
process.stdout.write(JSON.stringify(results));
});
"""
        result=subprocess.run(['node','-e',harness],input=qa['PRESENTED_COUNTER'],text=True,capture_output=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
        rows=json.loads(result.stdout)
        self.assertEqual(len(rows),3)
        # A complete observation is not smooth-video acceptance. Initial/tail
        # holes must fail the SAME existing 250 ms gate even at high mean FPS.
        for observed in rows:
            data=report();row=data['phases']['restored']
            row['observationComplete']=observed['complete']
            row['video']['maxFrameGapMs']=observed['maxGap']
            self.assertIn('restored:smoothness',qa['verdict'](data)['failures'])

    def test_phase_arms_existing_allow_missing_without_changing_duration_or_speech(self):
        for phase,seconds in qa['PHASES'].items():
            calls=[]
            def window(ui,duration,**kwargs):
                calls.append((duration,kwargs));return {'video':{},'observationComplete':True}
            ui=lambda op,**kwargs:speech(seconds) if op=='av_duplex_speech' else True
            with patch.dict(scope,capture_window=window,identity=lambda ui:('a','b','c')):
                row=qa['phase_sample'](ui,phase,('a','b','c'))
            self.assertEqual(calls,[(seconds,{'allow_missing':True})])
            self.assertTrue(row['speechVerdict']['passed'])


if __name__ == "__main__":
    unittest.main()
