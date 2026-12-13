import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import arena
import arena_match as match


class MatchTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        brief = ROOT / "examples/arena/web.json"
        self.args = argparse.Namespace(map=ROOT / "examples/feedback/web/project.json",
                                       brief=brief, run=root / "arena", out=root / "evidence", extra=[])
        task = json.loads(brief.read_bytes())["task"]
        arena.write(root / "plan", dict(task=task, rubric=["symptom", "control", "suite"]))
        arena.prepare(root / "plan", self.args.run)
        files = json.loads(self.args.map.read_bytes())
        entry = files["editable"][0]
        original = {p: (ROOT / p).read_text() for p in files["editable"] + files["support"]}
        for seat, value in (("a", "qty.valueAsNumber"), ("b", "Number(qty.value)")):
            updated = {**original, entry: original[entry].replace("Number(qty.value[0])", value)}
            diff = match.engine.make_patch(original, updated, [entry])
            arena.write(self.args.run / seat / "answer.txt", diff)
        arena.write(self.args.run / "b/receipt.json", dict(
            commit=match.engine.git(ROOT, "rev-parse", "HEAD").strip(), mode="engineering",
            model=arena.ROLES["B"], input_sha256=arena.digest(task), answer_sha256=arena.digest(diff),
            plan_sha256=arena.digest(arena.read(self.args.run / "plan.json"))))

    def test_same_baseline_multiple_examples_and_no_request(self):
        def measure(files, project, task, media):
            raw = files[project["editable"][0]]
            output = "$7" if "[0]" in raw else task["expected_stdout"]
            response = dict(exit=0, stdout=output, stderr="")
            return dict(symptom=[response, response], control=dict(exit=0, stdout="$14", stderr=""),
                        suite=dict(exit=0, stdout="$28", stderr=""))
        extra = json.loads(self.args.brief.read_bytes())
        extra["stdin"][0]["value"] = "101"
        extra["expected_stdout"] = "$707"
        self.args.extra = [self.args.out.parent / "hidden"]
        arena.write(self.args.extra[0], extra)
        with patch.object(match.engine, "measure", side_effect=measure) as observer:
            result = match.compare(self.args)
            self.assertEqual(observer.call_count, 6)
            self.assertEqual(result["eligible"], ["a", "b"])
            self.assertEqual(len(result["checks"]["b"]), 2)

    def test_tampered_candidate_b_stops_before_application(self):
        (self.args.run / "b/answer.txt").write_text("oops")
        with patch.object(match.engine, "measure") as observer, self.assertRaises(ValueError):
            match.compare(self.args)
        observer.assert_not_called()


if __name__ == "__main__":
    unittest.main()
