"""No network or model calls. Run the real Node driver when its sandbox is available."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import lead_feature as feature

CONFIG = ROOT / "examples/feedback/node/project.json"
CART = "examples/feedback/node/cart.cjs"
SPEC = dict(task="支持按加号分隔的数量清单，每件 $7。",
            examples=[dict(stdin="2+12\n", expected_stdout="$98\n"),
                      dict(stdin="4\n", expected_stdout="$28\n")])
PROPOSAL = dict(decision="propose", rationale="Sum each complete quantity",
                edits=[dict(path=CART, old="Number(quantity[0])",
                            new="quantity.split('+').reduce((n, part) => n + Number(part), 0)")])
REVIEW = dict(decision="approve", evidence="Preserves single counts", risk="Only decimal inputs checked")


class FeatureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(TemporaryDirectory()))
        self.input, self.out = self.tmp / "request.json", self.tmp / "result"
        feature.case.save(self.input, SPEC)
        self.head = feature.project.git(ROOT, "rev-parse", "HEAD").strip()
        self.args = ["--repo", str(ROOT), "--commit", self.head, "--map", str(CONFIG),
                     "--input", str(self.input), "--out", str(self.out)]

    def invoke(self, *args):
        return feature.run(feature.parse(list(map(str, args))))

    def fake_app(self, *, regression=False, wrong=False, failed=False):
        def run(files, argv, stdin, driver):
            fixed = "reduce" in files[CART]
            if argv != [CART]:
                return dict(exit=int(failed or (regression and fixed)), stdout="OK", stderr="")
            value = 28 if stdin == "4\n" else 98 if fixed and not wrong else 14
            return dict(exit=0, stdout=f"${value}\n", stderr="")
        self.enterContext(patch("benny_project.run", side_effect=run))

    def manual(self, review=REVIEW):
        first = self.invoke(*self.args)
        self.assertEqual(first["status"], "awaiting_proposal")
        feature.case.save(Path(first["response"]), PROPOSAL)
        second = self.invoke("--continue", self.out)
        self.assertEqual(second["status"], "awaiting_review")
        review_input = feature.case.read(Path(second["request"]))["data"]
        self.assertNotIn("rationale", json.dumps(review_input))
        self.assertIn("diff", review_input)
        self.assertFalse((self.out / "candidate.patch").exists())
        feature.case.save(Path(second["response"]), review)
        return self.invoke("--continue", self.out)

    def test_real_node_cli_and_replay(self):
        def run(*args):
            result = subprocess.run([sys.executable, "-IB", ROOT / "tools/lead_feature.py", *args],
                                    text=True, capture_output=True, timeout=60)
            if result.returncode and any(message in result.stderr for message in (
                    "sandbox_apply: Operation not permitted", "requires bubblewrap",
                    "requires Node installed", "bwrap: Creating new namespace failed",
                    "bwrap: No permissions to create")):
                self.skipTest(result.stderr)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)
        value = run(*self.args)
        for stage, answer in (("proposal", PROPOSAL), ("review", REVIEW)):
            self.assertEqual(value["status"], "awaiting_" + stage)
            feature.case.save(Path(value["response"]), answer)
            value = run("--continue", self.out)
        self.assertEqual(value["status"], "ready_for_review")
        self.assertEqual(feature.case.read(self.out / "before.json")["examples"][0]["stdout"], "$14\n")
        self.assertEqual(feature.case.read(self.out / "after.json")["examples"][0]["stdout"], "$98\n")
        self.assertEqual(run("--replay", self.out)["status"], "replay_passed")
        self.assertNotIn("reduce", (ROOT / CART).read_text())

    def test_dispatch_two_independent_roles_and_replay_without_model(self):
        self.fake_app()
        stages = []
        def worker(request, response):
            stages.append(request.name)
            feature.case.save(response, REVIEW if request.name.startswith("review") else PROPOSAL)
        with patch("benny_watch.worker", side_effect=worker):
            result = self.invoke(*self.args, "--codex")
            self.assertEqual(result["status"], "ready_for_review")
            self.assertEqual(feature.case.read(self.out / "report.json")["files"], [CART])
            self.assertEqual(self.invoke("--replay", self.out)["proof"], result["proof"])
            self.assertEqual(stages, ["proposal.request.json", "review.request.json"])
            Path(result["patch"]).write_text("tampered")
            with self.assertRaises(ValueError):
                self.invoke("--replay", self.out)

    def test_refuse_unapproved_or_changed_inputs(self):
        self.fake_app()
        for spec in (dict(SPEC, examples=[]), dict(SPEC, command="touch never"),
                     dict(SPEC, examples=SPEC["examples"] * 2)):
            feature.case.save(self.input, spec)
            with self.assertRaises(ValueError):
                self.invoke(*self.args)
        feature.case.save(self.input, SPEC)
        self.invoke(*self.args)
        with self.assertRaises(FileExistsError):
            self.invoke(*self.args)
        job = feature.case.read(self.out / "task.json")
        job["spec"]["task"] = "other task"
        feature.case.save(self.out / "task.json", job)
        with self.assertRaises(ValueError):
            self.invoke("--continue", self.out)

    def test_review_rejection_yields_no_patch(self):
        self.fake_app()
        self.assertEqual(self.manual(dict(REVIEW, decision="reject"))["status"], "rejected")
        self.assertFalse((self.out / "candidate.patch").exists())

    def test_cannot_edit_support_or_prepopulate_review(self):
        self.fake_app()
        first = self.invoke(*self.args)
        invalid = dict(PROPOSAL, edits=[dict(path="examples/feedback/node/smoke.cjs", old="28", new="42")])
        feature.case.save(Path(first["response"]), invalid)
        with self.assertRaises(ValueError):
            self.invoke("--continue", self.out)
        feature.case.save(Path(first["response"]), PROPOSAL)
        feature.case.save(self.out / "review.json", REVIEW)
        with self.assertRaises(ValueError):
            self.invoke("--continue", self.out)

    def test_regression_blocks_export(self):
        self.fake_app(regression=True)
        feature.case.save(Path(self.invoke(*self.args)["response"]), PROPOSAL)
        self.assertEqual(self.invoke("--continue", self.out)["status"], "regression")
        self.assertFalse((self.out / "candidate.patch").exists())

    def test_missing_feature_does_not_reach_review(self):
        self.fake_app(wrong=True)
        feature.case.save(Path(self.invoke(*self.args)["response"]), PROPOSAL)
        self.assertEqual(self.invoke("--continue", self.out)["status"], "acceptance_failed")
        self.assertFalse((self.out / "review.request.json").exists())

    def test_broken_baseline_stops_before_model(self):
        self.fake_app(failed=True)
        with patch("benny_watch.worker") as worker:
            self.assertEqual(self.invoke(*self.args, "--codex")["status"], "baseline_failed")
            worker.assert_not_called()


if __name__ == "__main__":
    unittest.main()
