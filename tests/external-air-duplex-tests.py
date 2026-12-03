"""Локальные отрицательные проверки WAN-измерителя; сеть и Pulse не запускаются."""
from contextlib import contextmanager, nullcontext
import copy
import json
from pathlib import Path
import runpy
import subprocess
import tempfile
import types
import unittest
from unittest.mock import patch

qa = runpy.run_path(str(Path(__file__).with_name("external-air-duplex.py")))
scope = qa["runner"].__globals__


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
            if op == "duplex_camera_state": return {"inactiveVerified": True, "stopButtons": 0}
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
                    return {"inactiveVerified": inactive, "stopButtons": 0 if inactive else 1}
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


if __name__ == "__main__":
    unittest.main()
