"""Pure checks for native replay scheduling, source identity and acceptance."""

import copy
import math
from pathlib import Path
import runpy
import struct
import unittest
from unittest.mock import patch

Q = runpy.run_path(str(Path(__file__).with_name("air-reserve-replay.py")))


def case(target, underruns, *, baseline=False):
    return {
        "plannedJitter": [{"label": "protected-repeat", "actualBufferBefore": {"target": target},
                           "underflows": list(range(underruns))}],
        "exactSpokenPcm": {"allWhole": False, "phrases": [{"sourceStartSeconds": 11, "byteIdentical": False}]},
        "spokenContent": {"allNonMarkerFramesUnchanged": not baseline, "wholeSpokenPhrases": 10,
                          "expectedPhrases": 10}, "pcmConservation": True,
        "speech": {"allThreePartsFound": True, "words": [{"sourceStartSeconds": 37.2,
                    "minimumCorrelation": 1., "partStartSpreadMs": 0.}]}, "callbackErrors": [],
        "controlledInputScheduleValid": True, "underflowsBeforeSeed": [],
        "underflowsDuringInput": list(range(4 if baseline else 3)),
        "nativePauseTotalMs": 1300 if baseline else 1200, "nativePauseMaxMs": 500,
    }


class ReplayChecks(unittest.TestCase):
    def test_exact_intended_completed_write_deadlines(self):
        due = Q["due_seconds"]
        deadlines = [due(i) for i in range(Q["SECONDS"] * 50)]
        self.assertEqual(deadlines, sorted(deadlines))
        for at, gap, _ in Q["INTERVENTIONS"]:
            index = round(at / .02)
            self.assertAlmostEqual(due(index) - due(index - 1), gap, places=10)
            held = [i for i in range(index, len(deadlines)) if due(i) == due(index)]
            self.assertGreater(len(held), 2)
            self.assertEqual(held, list(range(held[0], held[-1] + 1)))

    def test_pinned_sources_only_change_reserve(self):
        baseline = Path(__file__).with_name("fixtures") / "reserve-replay-baseline/air_playout.py"
        candidate = Path(__file__).resolve().parents[1] / "browser/tor-browser/linux/air_playout.py"
        self.assertEqual(Q["verify_sources"](baseline, candidate)["candidate"], Q["CANDIDATE_SHA"])
        original = Path.read_bytes
        def altered(path):
            return original(path) + (b"\n# changed\n" if path == candidate else b"")
        with patch.object(Path, "read_bytes", altered):
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                Q["verify_sources"](baseline, candidate)

    def test_full_speech_check_allows_only_outside_word_removal(self):
        raw = struct.pack("<200h", *range(200))
        words = [range(12), range(12)]
        starts = (0, 100 / 48000)
        self.assertTrue(Q["exact_speech"](raw, raw, words, starts)["allWhole"])
        quiet_cut = raw[:100] + raw[110:]
        self.assertTrue(Q["exact_speech"](raw, quiet_cut, words, starts)["allWhole"])
        speech_cut = raw[:10] + raw[12:]
        self.assertFalse(Q["exact_speech"](raw, speech_cut, words, starts)["allWhole"])
        swapped = raw[200:224] + raw[:24]
        self.assertFalse(Q["exact_speech"](raw, swapped, words, starts)["allWhole"])

    def test_acceptance_requires_native_control_and_preservation(self):
        good = {"baseline": case(220, 1, baseline=True), "candidate": case(420, 0)}
        self.assertTrue(Q["compare"](good)["passed"])
        mutations = (
            ("baseline", "controlledInputScheduleValid", False),
            ("candidate", "underflowsBeforeSeed", [123]),
            ("candidate", "callbackErrors", ["callback"]),
            ("candidate", "pcmConservation", False),
            ("candidate", "spokenContent", {"allNonMarkerFramesUnchanged": False}),
            ("candidate", "speech", {"allThreePartsFound": False}),
        )
        for endpoint, key, value in mutations:
            with self.subTest(endpoint=endpoint, key=key):
                bad = copy.deepcopy(good); bad[endpoint][key] = value
                self.assertFalse(Q["compare"](bad)["passed"])

    def test_wrong_native_level_and_any_protected_underflow_fail(self):
        for target, baseline_count, candidate_count in ((420, 0, 1), (220, 1, 0), (420, 1, 1), (420, 2, 1)):
            with self.subTest(target=target, baseline=baseline_count, candidate=candidate_count):
                result = Q["compare"]({"baseline": case(220, baseline_count, baseline=True),
                                       "candidate": case(target, candidate_count)})
                self.assertFalse(result["passed"])

    def test_zero_to_zero_accepts_absolute_protection_without_claiming_improvement(self):
        data = {"baseline": case(220, 0, baseline=True), "candidate": case(420, 0)}
        data["baseline"]["underflowsDuringInput"] = [1, 2, 3]
        result = Q["compare"](data)
        self.assertTrue(result["passed"])
        self.assertTrue(result["protectedRepeatWithoutUnderflow"])
        self.assertTrue(result["baselineKnownSpeechMutationReproduced"])
        self.assertFalse(result["fewerPreventableUnderruns"])
        self.assertFalse(result["strictImprovementObserved"])

    def test_one_to_zero_retains_strict_improvement_observation(self):
        result = Q["compare"]({"baseline": case(220, 1, baseline=True), "candidate": case(420, 0)})
        self.assertTrue(result["passed"])
        self.assertTrue(result["protectedRepeatWithoutUnderflow"])
        self.assertTrue(result["fewerPreventableUnderruns"])
        self.assertTrue(result["strictImprovementObserved"])

    def test_zero_to_zero_still_requires_both_speech_controls_and_no_total_regression(self):
        good = {"baseline": case(220, 0, baseline=True), "candidate": case(420, 0)}
        for endpoint in ("baseline", "candidate"):
            with self.subTest(speech=endpoint):
                bad = copy.deepcopy(good)
                bad[endpoint]["spokenContent"]["allNonMarkerFramesUnchanged"] = endpoint == "baseline"
                self.assertFalse(Q["compare"](bad)["passed"])
        bad = copy.deepcopy(good)
        bad["baseline"]["exactSpokenPcm"]["phrases"][0]["byteIdentical"] = True
        self.assertFalse(Q["compare"](bad)["passed"])
        bad = copy.deepcopy(good)
        bad["candidate"]["underflowsDuringInput"] = list(range(5))
        self.assertFalse(Q["compare"](bad)["passed"])

    def test_zero_to_zero_retains_schedule_and_history_guards(self):
        good = {"baseline": case(220, 0, baseline=True), "candidate": case(420, 0)}
        for endpoint in ("baseline", "candidate"):
            bad = copy.deepcopy(good)
            bad[endpoint]["controlledInputScheduleValid"] = False
            self.assertFalse(Q["compare"](bad)["passed"])
            bad = copy.deepcopy(good)
            bad[endpoint]["underflowsBeforeSeed"] = [1]
            self.assertFalse(Q["compare"](bad)["passed"])
        bad = copy.deepcopy(good)
        bad["candidate"]["plannedJitter"][0]["actualBufferBefore"] = {"target": 220}
        self.assertFalse(Q["compare"](bad)["passed"])

    def test_marker_only_cut_preserves_every_speech_sample(self):
        period = [int(1200 * math.sin(2 * math.pi * i / 75)) for i in range(75)]
        marker = struct.pack("<960h", *(period[i % 75] for i in range(960)))
        voice = list(struct.unpack("<960h", marker)); voice[450] += 18
        speech = struct.pack("<960h", *voice)
        def shorten(frame):
            return frame[:400 * 2] + frame[550 * 2:]
        source = marker + speech
        check = Q["preserved_content"]
        protected = check(source, shorten(marker) + speech, marker * 2, shorten, [range(960)], [.02])
        self.assertTrue(protected["allNonMarkerFramesUnchanged"])
        self.assertEqual(protected["wholeSpokenPhrases"], 1)
        changed = check(source, shorten(marker) + shorten(speech), marker * 2, shorten, [range(960)], [.02])
        self.assertFalse(changed["allNonMarkerFramesUnchanged"])
        self.assertEqual(changed["failedFrame"], 1)
        self.assertFalse(check(source, speech + marker, marker * 2, shorten, [range(960)], [.02])["allNonMarkerFramesUnchanged"])
        self.assertFalse(check(source, source[:-2], marker * 2, shorten, [range(960)], [.02])["allNonMarkerFramesUnchanged"])

    def test_raw_span_identity_remains_separate_from_strict_content_proof(self):
        good = {"baseline": case(220, 1, baseline=True), "candidate": case(420, 0)}
        self.assertFalse(good["candidate"]["exactSpokenPcm"]["allWhole"])
        self.assertTrue(Q["compare"](good)["passed"])
        good["candidate"]["underflowsDuringInput"] = list(range(5))
        self.assertFalse(Q["compare"](good)["passed"])
        good["candidate"]["underflowsDuringInput"] = []
        good["candidate"]["speech"]["words"][0]["partStartSpreadMs"] = 400
        self.assertFalse(Q["compare"](good)["passed"])

    def test_negative_control_must_reproduce_non_marker_mutation(self):
        data = {"baseline": case(220, 1, baseline=True), "candidate": case(420, 0)}
        data["baseline"]["spokenContent"]["allNonMarkerFramesUnchanged"] = True
        self.assertFalse(Q["compare"](data)["passed"])


if __name__ == "__main__":
    unittest.main()
