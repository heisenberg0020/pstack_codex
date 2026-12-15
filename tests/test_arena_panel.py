"""Exercise the handoff protocol with scripted, offline answer files."""
import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))
import arena_panel as panel
from test_arena_engineer import ENTRY, MAP, measurements


class PanelTests(unittest.TestCase):
    def setUp(self):
        self.api = self.enterContext(patch("arena_engineer.api.complete", side_effect=AssertionError("No API")))
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.run = self.root / "panel"
        self.out = self.root / "result"
        self.roles = dict(controller="first/lead", candidates=["first/a", "second/b", "third/c", "first/d", "third/e"],
                          judges=["second/reviewer"], rubric=["correctness", "readability", "scope"])
        panel.write(self.root / "roles.json", self.roles)
        brief = ROOT / "examples/arena/cart.json"
        extra = dict(panel.load(brief), stdin="101\n", expected_stdout="$707\n")
        panel.write(self.root / "hidden.json", extra)
        self.args = argparse.Namespace(map=MAP, brief=brief, panel=self.root / "roles.json",
                                       extra=[self.root / "hidden.json"], run=self.run)
        panel.prepare(self.args)
        self.source = (ROOT / ENTRY).read_text()
        for i, replacement in enumerate(("Number(quantity)", "Number.parseInt(quantity, 10)",
                                         "+quantity", "Number(quantity.slice(0, 2))"), 1):
            changed = self.source.replace("Number(quantity[0])", replacement)
            if i == 2:
                changed = changed.replace("exports = total;", "exports = input => total(String(input));")
            diff = panel.engine.make_patch({ENTRY: self.source}, {ENTRY: changed}, [ENTRY])
            panel.write(self.run / f"candidate-{i}/answer.patch", diff)

    def judge(self, disagree=False):
        outcome = panel.review(self.run)
        self.assertEqual(outcome["dropouts"], ["candidate-5"])
        self.assertEqual(outcome["failed"], ["candidate-4"])
        self.assertEqual(outcome["labels"], ["X1", "X2", "X3"])
        mapping = {v: k for k, v in panel.load(self.run / "mapping.json").items()}
        self.a, self.b = mapping["candidate-1"], mapping["candidate-2"]
        for i in range(2):
            folder = self.run / f"judge-{i}"
            sheet = panel.load(folder / "request.json")
            raw = json.dumps(sheet)
            for hidden in ("third/c", "candidate-1", "first/lead", "candidate-4", "second/b", "$707"):
                self.assertNotIn(hidden, raw)
            self.graft = next(k for k, change in sheet["edits"].items() if "exports" in change["after"])
            self.overlap = next(k for k in sheet["edits"] if k.startswith(self.b + ".") and k != self.graft)
            best = self.b if disagree and i else self.a
            ratings = {label: dict(scores=[2, 2, 2 if label == best else 1], reason="Prefer complete decimal counts")
                       for label in sheet["labels"]}
            panel.write(folder / "response.json", dict(request_id=sheet["request_id"], ratings=ratings,
                        grafts={self.graft: "Normalize programmatic inputs"} if best == self.a else {}))

    def fake_driver(self):
        def measure(files, project, task, media):
            code = files[ENTRY]
            if "quantity[0]" in code or ("slice" in code and task["stdin"] == "101\n"):
                return measurements("$7\n")
            return measurements(task["expected_stdout"])
        self.enterContext(patch("arena_engineer.measure", side_effect=measure))

    def test_node_real_cli_auto_graft_replays_hidden_cases(self):
        try:
            self.judge()
        except RuntimeError as exc:
            if any(s in str(exc) for s in ("sandbox_apply: Operation not permitted", "requires bubblewrap",
                                           "requires Node installed", "bwrap: Creating new namespace failed",
                                           "bwrap: No permissions to create")):
                self.skipTest(str(exc))
            raise
        result = panel.finish(self.run, self.out)
        self.assertEqual(result["status"], "ready_for_review")
        self.assertEqual(result["decision"]["base"], self.a)
        patch_text = panel.read(self.out / "candidate.patch")
        self.assertIn("7 * Number(quantity)", patch_text)
        self.assertIn("input => total(String(input))", patch_text)
        self.assertEqual(panel.load(self.out / "replay/1/merged.json")["symptom"][0]["stdout"], "$707\n")
        self.assertEqual(self.source, (ROOT / ENTRY).read_text())
        self.api.assert_not_called()

    def test_disagreement_conflict_and_explicit_resolution(self):
        self.fake_driver()
        self.judge(disagree=True)
        first = panel.finish(self.run, self.out)
        self.assertEqual(first["status"], "needs_decision")
        self.assertFalse((self.out / "candidate.patch").exists())
        choice = self.root / "pick.json"
        decision = dict(base=self.a, reason="Preserve whole decimal input", grafts={self.overlap: "Other edit"},
                        review_sha256=first["review_sha256"])
        panel.write(choice, dict(decision, review_sha256="other"))
        with self.assertRaises(ValueError):
            panel.finish(self.run, self.root / "ignored", choice)
        choice.write_text(json.dumps(decision))
        conflict = panel.finish(self.run, self.root / "conflict", choice)
        self.assertEqual(conflict["status"], "conflict")
        self.assertIn(self.overlap, conflict["conflict"])
        self.assertFalse((self.root / "conflict/candidate.patch").exists())
        choice.write_text(json.dumps(dict(decision, grafts={self.graft: "Retain portable input conversion"})))
        self.assertEqual(panel.finish(self.run, self.root / "fixed", choice)["status"], "ready_for_review")

    def test_failure_after_synthesis_prevents_export(self):
        self.fake_driver()
        self.judge()
        with patch("arena_engineer.measure", return_value=measurements("$7\n")):
            result = panel.finish(self.run, self.out)
        self.assertEqual(result["status"], "regression")
        self.assertFalse((self.out / "candidate.patch").exists())

    def test_changed_answer_incomplete_ballot_and_changed_request_are_blocked(self):
        self.fake_driver()
        self.judge()
        response = self.run / "judge-1/response.json"
        ballot = panel.load(response)
        for bad in (dict(ballot, ratings={}), dict(ballot, request_id="other"),
                    dict(ballot, grafts={"X7.1": "not eligible"})):
            response.write_text(json.dumps(bad))
            with self.assertRaises(ValueError):
                panel.finish(self.run, self.out)
        response.write_text(json.dumps(ballot))
        for name in ("judge-0/request.json", "candidate-2/answer.patch", "case-0.json"):
            path = self.run / name
            saved = path.read_text()
            path.write_text(saved.replace("12", "24") if name.startswith("case") else saved + "\n")
            with self.assertRaises(ValueError):
                panel.finish(self.run, self.out)
            path.write_text(saved)
        self.assertFalse(self.out.exists())

    def test_rejects_same_provider_judge_and_excludes_ineligible(self):
        with self.assertRaises(ValueError):
            panel.config(dict(self.roles, judges=["first/model"]))
        with patch("arena_engineer.measure", return_value=measurements("$7\n")):
            self.assertEqual(panel.review(self.run)["status"], "insufficient_candidates")
        self.assertFalse((self.run / "judge-0").exists())

    def test_changed_or_missing_observation_stops_before_synthesis(self):
        self.fake_driver()
        self.judge()
        for name in ("0/before.json", "0/candidate-1.json", "1/brief.json", "1/candidate-4.json"):
            observation = self.run / "checks" / name
            saved = observation.read_bytes()
            with self.subTest(name=name):
                observation.write_bytes(saved + b" ")
                with self.assertRaisesRegex(ValueError, "check evidence"):
                    panel.finish(self.run, self.out)
                observation.unlink()
                with self.assertRaisesRegex(ValueError, "check evidence"):
                    panel.finish(self.run, self.out)
                observation.write_bytes(saved)
        self.assertFalse(self.out.exists())
        self.assertEqual(panel.finish(self.run, self.out)["status"], "ready_for_review")

    def test_malformed_seats_are_isolated_then_frozen(self):
        self.fake_driver()
        for i, raw in enumerate((b" \t\n", b"bad\r\n", b"\xff"), 3):
            (self.run / f"candidate-{i}/answer.patch").write_bytes(raw)
        result = panel.review(self.run)
        self.assertEqual(result["malformed"], ["candidate-3", "candidate-4", "candidate-5"])
        self.assertEqual(result["labels"], ["X1", "X2"])
        for i in range(2):
            judge = self.run / f"judge-{i}"
            request = panel.load(judge / "request.json")
            panel.write(judge / "response.json", dict(request_id=request["request_id"], ratings={
                "X1": dict(scores=[2, 2, 2], reason="Preferred"),
                "X2": dict(scores=[2, 2, 1], reason="More changes"),
            }))
        self.assertEqual(panel.finish(self.run, self.out)["status"], "ready_for_review")
        (self.run / "candidate-3/answer.patch").write_bytes(b" \n")
        with self.assertRaisesRegex(ValueError, "Changed submission"):
            panel.finish(self.run, self.root / "stale")


if __name__ == "__main__":
    unittest.main()
