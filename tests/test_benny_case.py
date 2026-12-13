"""Test the chat protocol with synthetic worker replies. No model or network needed."""
from pathlib import Path
import json
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import benny_case as benny


TRIAGE = dict(kind="bug", gate="open", reason="Subtracts rather than adds", area="app.py",
              stdin="2\n", expected_stdout="3\n", wrong_signal="1\n", control_stdin="0\n")
REPAIR = dict(decision="repair", cause="wrong operation", evidence="one instead of three",
              edits=[dict(path="app.py", old="n-1", new="n+1")])
REVIEW = dict(decision="approve", evidence="two corrected observations", risk="zero protected")


def observation(output):
    return dict(exit=0, stdout=output, stderr="")


def evidence(answer, control="0\n"):
    return dict(symptom=[observation(answer), observation(answer)],
                control=observation(control), suite=observation("OK"))


class InvestigationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / "app"
        self.repo.mkdir()
        self.config = self.root / "project.json"
        self.src = self.repo / "app.py"
        self.src.write_text("n = int(input())\nprint(n-1 if n else 0)\n")
        (self.repo / "test.py").write_text("print('OK')\n")
        benny.save(self.config, dict(entry="app.py", editable=["app.py"], support=["test.py"],
                                    repository="sample/app", tests=["test.py"]))
        self.git("init", "-q")
        self.git("add", "app.py", "test.py")
        self.git("commit", "-qm", "baseline")
        self.args = ["--repo", str(self.repo), "--map", str(self.config), "--out", str(self.root / "cases")]
        self.call = patch("benny_case.exercise", side_effect=lambda files, *_:
                          evidence("3\n" if "n+1" in files["app.py"] else "1\n"))
        self.exercise = self.call.start()
        self.addCleanup(self.call.stop)

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-c", "user.name=Local", "-c", "user.email=local@example.invalid",
             "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
            cwd=self.repo, text=True).strip()

    def start(self, *flags):
        value = benny.process(benny.parse(["investigate", *self.args,
                                          *(flags or ("--text", "Wrong increment"))]))
        self.folder = Path(value["case"])
        return value["status"]

    def reply(self, role, value):
        benny.save(self.folder / (role + ".json"), value)
        return self.resume()

    def resume(self, action="continue"):
        return benny.process(benny.parse([action, str(self.folder)]))["status"]

    def test_real_cli_on_unregistered_bug_with_recorded_role_replies(self):
        self.call.stop()
        tool = Path(__file__).resolve().parents[1] / "tools/benny.py"

        def invoke(*args):
            proc = subprocess.run([sys.executable, "-IB", tool, *args], capture_output=True,
                                  text=True, timeout=60)
            if proc.returncode and any(message in proc.stderr for message in (
                    "sandbox_apply: Operation not permitted", "requires bubblewrap",
                    "bwrap: Creating new namespace failed", "bwrap: No permissions to create")):
                self.skipTest(proc.stderr)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)

        first = invoke("investigate", *self.args, "--text", "输入 2 应加一，却输出 1")
        self.assertEqual(first["status"], "awaiting_triage")
        folder = Path(first["case"])
        for role, reply, status in [("triage", TRIAGE, "awaiting_repair"),
                                    ("repair", REPAIR, "awaiting_review"),
                                    ("review", REVIEW, "ready_for_review")]:
            self.assertTrue((folder / (role + ".request.json")).exists())
            benny.save(folder / (role + ".json"), reply)
            self.assertEqual(invoke("continue", folder)["status"], status)
        self.assertEqual(invoke("replay", folder)["status"], "replay_passed")
        self.assertEqual(benny.read(folder / "before.json")["symptom"], [observation("1\n")] * 2)
        self.assertEqual(benny.read(folder / "after.json")["symptom"], [observation("3\n")] * 2)
        self.git("apply", "--check", str(folder / "candidate.patch"))
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_end_to_end_and_changed_export(self):
        self.assertEqual(self.start(), "awaiting_triage")
        self.assertEqual(self.reply("triage", TRIAGE), "awaiting_repair")
        self.assertEqual(self.reply("repair", REPAIR), "awaiting_review")
        candidate = self.folder / "candidate.patch"
        self.assertFalse(candidate.exists())
        self.assertEqual(self.reply("review", REVIEW), "ready_for_review")
        self.git("apply", "--check", str(candidate))
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(self.start(), "duplicate")
        self.assertEqual(self.resume("replay"), "replay_passed")
        candidate.write_text("changed")
        with self.assertRaisesRegex(RuntimeError, "Saved proposal"):
            self.start()
        with self.assertRaisesRegex(RuntimeError, "Exported patch"):
            self.resume("replay")

    def test_owner_existing_artifact_and_ignored_events(self):
        self.assertEqual(self.start("--text", "See PR #25"), "verify_only")
        issue = dict(number=4, state="open", title="defect",
                     html_url="https://github.com/sample/app/issues/4", assignees=[{"login": "fixer"}])
        snapshot = self.root / "event.json"
        benny.save(snapshot, issue)
        self.assertEqual(self.start("--event", str(snapshot)), "owned")
        benny.save(snapshot, dict(issue, state="closed"))
        self.assertEqual(self.start("--event", str(snapshot)), "ignored")
        self.exercise.assert_not_called()

    def test_new_owner_on_live_issue_aborts_work(self):
        issue = dict(number=5, state="open", title="defect",
                     html_url="https://github.com/sample/app/issues/5")
        with patch("benny_case.fetch_issue", return_value=json.dumps(issue)) as api:
            self.assertEqual(self.start("--issue", "5"), "awaiting_triage")
            self.assertEqual(self.reply("triage", TRIAGE), "awaiting_repair")
            api.return_value = json.dumps(dict(issue, assignee={"login": "bob"}))
            with self.assertRaisesRegex(RuntimeError, "Re-triage"):
                self.reply("repair", REPAIR)
        self.assertFalse((self.folder / "candidate.patch").exists())

    def test_existing_commit_only_verifies(self):
        base = self.git("rev-parse", "HEAD")
        self.src.write_text(self.src.read_text().replace("n-1", "n+1"))
        (self.repo / "test.py").write_text("print('Different tests')\n")
        self.git("commit", "-qam", "existing fix")
        sha = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "--detach", base)
        self.assertEqual(self.start("--text", "Try PR #4", "--verify-commit", sha), "awaiting_triage")
        self.assertEqual(self.reply("triage", dict(TRIAGE, gate="verify_only")), "awaiting_review")
        self.assertEqual(self.exercise.call_args.args[0]["test.py"], "print('OK')\n")
        self.assertEqual(self.reply("review", REVIEW), "verified_existing_fix")
        self.assertEqual(self.resume("replay"), "replay_passed")
        self.assertFalse((self.folder / "repair.request.json").exists())
        self.assertFalse((self.folder / "candidate.patch").exists())

    def test_no_repair_without_two_exact_failures(self):
        flaky = evidence("1\n")
        flaky["symptom"][1] = observation("3\n")
        for seen, status in [(flaky, "different_symptom"), (evidence("8\n"), "different_symptom"),
                             (evidence("3\n"), "not_reproduced")]:
            self.start("--text", str(seen))
            self.exercise.side_effect = None
            self.exercise.return_value = seen
            self.assertEqual(self.reply("triage", TRIAGE), status)
            self.assertFalse((self.folder / "repair.request.json").exists())

    def test_out_of_scope_unauthorized_or_premature_edits(self):
        self.start()
        self.reply("triage", TRIAGE)
        for path in ("test.py", "../other.py"):
            with self.assertRaisesRegex(ValueError, "Out-of-scope"):
                self.reply("repair", dict(REPAIR, edits=[dict(REPAIR["edits"][0], path=path)]))
        with self.assertRaisesRegex(ValueError, "fields"):
            self.reply("repair", dict(REPAIR, command="echo"))
        self.start("--text", "premature")
        benny.save(self.folder / "review.json", REVIEW)
        self.reply("triage", TRIAGE)
        with self.assertRaisesRegex(ValueError, "prior request"):
            self.reply("repair", REPAIR)

    def test_refuse_coverage_drift_even_when_suite_exits_zero(self):
        self.start()
        baseline = evidence("1\n")
        baseline["suite"]["stderr"] = "Ran 5 tests in 0.72s\nOK"
        drift = evidence("1\n")
        drift["suite"]["stderr"] = "Ran 1 test in 0.10s\nOK (skipped=1)"
        self.exercise.side_effect = [baseline, drift]
        self.reply("triage", TRIAGE)
        with self.assertRaisesRegex(RuntimeError, "results changed"):
            self.reply("repair", REPAIR)

    def test_skip_unmapped_feedback_and_owned_reports(self):
        for category in ("feature", "question", "performance", "needs_info", "reroute"):
            self.start("--text", category)
            self.assertEqual(self.reply("triage", dict(TRIAGE, kind=category)), category)
        self.start("--text", "I'll fix it")
        self.assertEqual(self.reply("triage", dict(TRIAGE, gate="owned")), "owned")
        self.exercise.assert_not_called()

    def test_wrong_fix_regression_and_rejection(self):
        self.start()
        self.reply("triage", TRIAGE)
        self.exercise.side_effect = [evidence("1\n"), evidence("4\n")]
        self.assertEqual(self.reply("repair", REPAIR), "fix_failed")
        self.start("--text", "regression")
        self.exercise.side_effect = [evidence("1\n"), evidence("1\n"), evidence("3\n", "9\n")]
        self.reply("triage", TRIAGE)
        self.assertEqual(self.reply("repair", REPAIR), "regression")
        self.start("--text", "bad diff")
        self.exercise.side_effect = lambda f, *_: evidence("3\n" if "n+1" in f["app.py"] else "1\n")
        self.reply("triage", TRIAGE)
        self.reply("repair", REPAIR)
        self.assertEqual(self.reply("review", dict(REVIEW, decision="reject")), "rejected")
        self.assertFalse((self.folder / "candidate.patch").exists())


if __name__ == "__main__":
    unittest.main()
