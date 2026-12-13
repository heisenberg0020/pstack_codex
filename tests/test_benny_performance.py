"""Performance repair gates with deterministic clocks, plus the real CLI in check_benny_performance.py."""
import copy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import benny_case as case
import benny_performance as perf
from benny_project import check_map

MAP = json.loads((ROOT / "examples/feedback/performance/project.json").read_text())
PLAN = dict(stdin="10000\n", control_stdin="5\n", expected_stdout="20000\n")
TARGET = dict(stdout=PLAN["expected_stdout"], stderr="", exit=0)


def result(ms, control=40):
    return dict(stable=True, symptom=TARGET, control=dict(TARGET, stdout="5\n"),
                suite=dict(TARGET, stdout="OK\n"),
                timing=dict(symptom_ms=[ms] * 5, control_ms=[control] * 5,
                            symptom_median_ms=ms, control_median_ms=control))


class PerformanceTests(unittest.TestCase):
    def test_operator_thresholds_only_and_cli_drivers(self):
        check_map(MAP)
        check_map(dict(case.read(ROOT / "examples/feedback/node/project.json"), performance=MAP["performance"]))
        with self.assertRaises(ValueError):
            check_map(dict(case.read(ROOT / "examples/feedback/web/project.json"), performance=MAP["performance"]))
        for bad in (dict(samples=True), dict(samples=2), dict(samples=11), dict(min_speedup=1),
                    dict(max_after_ms=float("nan")), dict(max_control_ratio=0.9), dict(command="sh")):
            with self.assertRaises(ValueError):
                check_map(dict(MAP, performance={**MAP["performance"], **bad}))

    def test_real_sampling_order_and_median_for_both_drivers(self):
        for driver in ("python", "node"):
            config = dict(MAP, driver=driver)
            calls = []
            def run(files, argv, stdin, selected):
                self.assertEqual(selected, driver)
                if stdin:
                    calls.append((files, stdin))
                return TARGET
            ticks = iter(t for ms in (10, 11, 500, 8, 7) for _ in range(4) for t in (0, ms * 1_000_000))
            with patch("benny_performance.perf_counter_ns", side_effect=ticks), patch("benny_performance.run", run):
                before, after = perf.sample(config, PLAN, "A", "B")
            self.assertEqual([version for version, s in calls if s == PLAN["stdin"]], list("ABBAABBAAB"))
            self.assertEqual(len(calls), 20)
            self.assertEqual(before["timing"]["control_median_ms"], 10)
            self.assertEqual(after["timing"]["symptom_median_ms"], 10)

    def test_baseline_cannot_count_output_errors_or_a_fast_input(self):
        for before, expected in ((dict(result(300), stable=False), "baseline_failed"),
                                 (dict(result(300), symptom=dict(TARGET, exit=1)), "baseline_failed"),
                                 (result(110), "not_reproduced")):
            with TemporaryDirectory() as temp, patch("benny_performance.sample", return_value=[before]):
                _, status = perf.baseline(Path(temp), MAP, PLAN, {}, TARGET, False)
                self.assertEqual(status, expected)

    def test_performance_is_conditional_on_all_correctness_and_timing_checks(self):
        before = result(200)
        for after, expected in ((result(121), "fix_failed"), (result(110), "fix_failed"),
                                (result(50, 81), "regression"), (dict(result(35), stable=False), "regression"),
                                (dict(result(35), control=dict(TARGET, stdout="bad")), "regression"),
                                (dict(result(35), symptom=dict(TARGET, exit=1)), "regression"),
                                (dict(result(35), suite=dict(TARGET, stdout="skipped")), "regression"),
                                (result(100, 80), None)):
            after["paired_baseline"] = before["timing"]
            self.assertEqual(perf.evaluate(before, after, MAP["performance"]), expected)

    def test_replay_checks_fresh_speed_and_outputs_without_overwriting_saved_evidence(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        original = result(300)
        recorded = dict(result(45), paired_baseline=original["timing"])
        case.save(folder / "after.json", recorded)
        for fresh, expected in ((result(46), None), (result(152), "fix_failed"),
                                (dict(result(12), symptom=dict(TARGET, stdout="wrong")), "regression")):
            with patch("benny_performance.sample", return_value=[result(340), copy.deepcopy(fresh)]):
                actual, status = perf.compare(folder, MAP, PLAN, {}, {}, original, True)
                self.assertEqual(status, expected)
                self.assertEqual(actual, recorded)
                self.assertEqual(case.read(folder / "after.json"), recorded)


if __name__ == "__main__":
    unittest.main()
