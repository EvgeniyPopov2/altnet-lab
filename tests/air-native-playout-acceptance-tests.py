"""Pure acceptance regression: no Pulse, NumPy, audio processes or imports."""

import ast
import copy
import math
from pathlib import Path
import unittest

path = Path(__file__).with_name("air-native-playout.py")
tree = ast.parse(path.read_text("utf-8"))
function = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                and node.name == "adaptive_latency_acceptance")
context = {"math": math}
exec(compile(ast.Module(body=[function], type_ignores=[]), str(path), "exec"), context)
accept = context["adaptive_latency_acceptance"]


def observed():
    return {"targetsMs": [220, 700, 420, 220], "negotiatedMs": [170, 650, 370, 170],
            "firstMs": 420, "lastMs": 650,
            "speechAfterStalls": {"expected": 12, "whole": 12,
                "phrases": [{"whole": True, "delayMs": 656.125} for _ in range(12)]}}


class AcceptanceTests(unittest.TestCase):
    def test_real_stable_ci_plateau_keeps_old_failure_visible(self):
        result = accept(observed())
        self.assertTrue(result["boundedLatencyPassed"])
        self.assertFalse(result["oldCriterionPassed"])
        self.assertEqual(result["observedReserveBudgetMs"], 700)
        self.assertEqual(result["phraseDelaySpreadMs"], 0)

    def test_repeated_growing_delay_rejected_inside_overall_budget(self):
        data = observed()
        data["speechAfterStalls"]["phrases"] = [{"delayMs": value} for value in (600, 650, 720)]
        self.assertFalse(accept(data)["boundedLatencyPassed"])

    def test_absolute_delay_and_tail_must_obey_budget(self):
        for key in ("phrase", "tail"):
            with self.subTest(key=key):
                data = observed()
                if key == "phrase":
                    for phrase in data["speechAfterStalls"]["phrases"]:
                        phrase["delayMs"] = 801
                else:
                    data["lastMs"] = 801
                self.assertFalse(accept(data)["boundedLatencyPassed"])

    def test_budget_is_observed_not_hardcoded_to_recorded_650(self):
        data = observed(); data["targetsMs"] = [220]; data["negotiatedMs"] = [170]
        self.assertFalse(accept(data)["boundedLatencyPassed"])
        data["targetsMs"] = [900]; data["negotiatedMs"] = [850]
        self.assertEqual(accept(data)["localLatencyLimitMs"], 1000)

    def test_negotiated_reserve_cannot_enlarge_the_requested_budget(self):
        data = observed()
        data["negotiatedMs"] = [170, 5000, 370, 170]
        data["lastMs"] = 4500
        for phrase in data["speechAfterStalls"]["phrases"]:
            phrase["delayMs"] = 4500
        result = accept(data)
        self.assertFalse(result["measurementValid"])
        self.assertFalse(result["boundedLatencyPassed"])
        self.assertEqual(result["observedNegotiatedReserveMs"], 5000)
        self.assertEqual(result["localLatencyLimitMs"], 800)

    def test_missing_nonfinite_negative_measurements_are_rejected(self):
        for value in (None, float("nan"), float("inf"), -1):
            with self.subTest(value=value):
                data = observed(); data["speechAfterStalls"]["phrases"][0]["delayMs"] = value
                self.assertFalse(accept(data)["boundedLatencyPassed"])
        data = observed(); data["speechAfterStalls"]["phrases"] = []
        self.assertFalse(accept(data)["boundedLatencyPassed"])

    def test_existing_word_loss_targets_and_gap_assertions_remain_required(self):
        # Execute the actual adaptive assertion block with controlled report data.
        block = next(node for node in ast.walk(tree) if isinstance(node, ast.If)
                     and isinstance(node.test, ast.BoolOp)
                     and ast.unparse(node.test) == "args.adaptive and (not args.measure_only)")
        code = compile(ast.Module(body=block.body, type_ignores=[]), str(path), "exec")
        class Player:
            SHORT = 220
        data = observed()
        data.update(streamCount=1, audibleMs=27000, gapAtSeconds=[2.27], gapsMs=[230])
        data["adaptiveLatencyAcceptance"] = accept(data)
        exec(code, {"result": data, "air_playout": Player})
        for kind in ("word", "target", "gap", "audible"):
            with self.subTest(kind=kind):
                broken = copy.deepcopy(data)
                if kind == "word": broken["speechAfterStalls"]["whole"] = 11
                if kind == "target": broken["targetsMs"] = [220, 700]
                if kind == "gap": broken["gapAtSeconds"].append(6.1); broken["gapsMs"].append(50)
                if kind == "audible": broken["audibleMs"] = 26000
                with self.assertRaises(AssertionError):
                    exec(code, {"result": broken, "air_playout": Player})


if __name__ == "__main__":
    unittest.main()
