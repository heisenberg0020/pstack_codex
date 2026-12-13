"""No network or model. The Git tree test uses a disposable local repository."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import lead_fix as lead
from lead_pr import MonitorError

REPO = "example/app"
HEAD = "a1" * 20
NEXT = "b2" * 20
BRANCH = "fix/ci"
PROJECT = dict(repository=REPO, entry="app.py", editable=["app.py"], support=["smoke.py"], tests=["smoke.py"])
REPORT = "Quantity 12 should give 84"
REMOTE = f"https://github.com/{REPO}.git"


class LeadFixTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.out = self.root / "follow"
        self.project = self.root / "project.json"
        self.project.write_text(json.dumps(PROJECT))
        self.report = self.root / "input.txt"
        self.report.write_text(REPORT)
        self.pr = dict(number=17, state="open", draft=False,
                       head=dict(ref=BRANCH, sha=HEAD, repo=dict(full_name=REPO)),
                       base=dict(ref="release", repo=dict(full_name=REPO)))
        self.meta = dict(full_name=REPO, default_branch="main")
        self.check = dict(id=13, name="unit", head_sha=HEAD, conclusion="failure",
                          app={"slug": "github-actions"}, output={"annotations_count": 1})
        self.checks = dict(total_count=1, check_runs=[self.check])
        self.notes = [dict(title="Poteto regression", annotation_level="failure",
                           path="app.py", message=REPORT)]
        self.github = self.enterContext(patch("lead_fix.github", side_effect=self.read_api))
        self.inspect = self.enterContext(patch("lead_fix.inspect_pr", return_value={"state": "failed", "head": HEAD}))
        self.git = self.enterContext(patch("lead_fix.git", side_effect=self.local_git))
        self.worker = self.enterContext(patch("lead_fix.run", side_effect=self.verified))
        self.preview = self.enterContext(patch("lead_fix.preview", return_value=(b"verified", {"app.py": "ok"})))
        self.build = self.enterContext(patch("lead_fix.build_commit", return_value=NEXT))
        self.push = self.enterContext(patch("lead_fix.subprocess.run"))
        self.flags = ["--codex", "--map", str(self.project), "--repo", str(self.root), "--check", "unit"]

    def read_api(self, method, path):
        self.assertEqual(method, "GET")
        return {f"repos/{REPO}/pulls/17": self.pr, f"repos/{REPO}": self.meta,
                f"repos/{REPO}/commits/{HEAD}/check-runs?per_page=100": self.checks,
                f"repos/{REPO}/check-runs/13/annotations?per_page=100": self.notes}[path]

    def local_git(self, repo, *args):
        self.assertEqual(repo, self.root)
        return {("rev-parse", "HEAD"): HEAD, ("remote", "get-url", "--push", "origin"): REMOTE}[args]

    def verified(self, args):
        packet = dict(repo=str(self.root), commit=HEAD, project=PROJECT, verify=None, issue=None,
                      report=dict(target_pr=f"https://github.com/{REPO}/pull/17",
                                  text=args.failure_report.read_text(), source=f"local://lead-pr/17/{HEAD}"))
        folder = args.out / "cases" / lead.case.fingerprint(packet)
        folder.mkdir(parents=True, exist_ok=True)
        lead.case.save(folder / "case.json", packet)
        lead.case.save(folder / "result.json", dict(status="ready_for_review", patch_sha256="c" * 64, proof="ok"))
        lead.case.save(folder / "replayed.json", {"proof": "ok"})
        return dict(observation=dict(state="failed", head=HEAD),
                    local=dict(status="ready_for_review", proposal_recheck="passed",
                               case=str(folder.relative_to(args.out))))

    def invoke(self, *flags, branch=BRANCH):
        return lead.execute(lead.options(["--repository", REPO, "--pr", "17", "--head", HEAD,
                                          "--branch", branch, "--out", str(self.out), *flags]))

    def test_no_worker_or_push_without_separate_authority(self):
        self.assertEqual(self.invoke("--check", "unit")["status"], "failed")
        self.worker.assert_not_called()
        with self.assertRaises(ValueError):
            self.invoke("--push")
        self.assertEqual(self.invoke(*self.flags)["status"], "ready_for_review")
        self.build.assert_not_called()
        self.push.assert_not_called()

    def test_default_draft_and_closed_block_work_even_if_ci_says_failed(self):
        for state, draft in (("open", True), ("closed", False)):
            self.pr.update(state=state, draft=draft)
            self.assertEqual(self.invoke(*self.flags, "--push")["status"], "blocked")
        self.worker.assert_not_called()
        self.push.assert_not_called()

    def test_explicit_draft_inspection_uses_distinct_success_status(self):
        self.pr.update(draft=True)
        self.inspect.return_value = dict(state="draft_green", head=HEAD)
        result = self.invoke(*self.flags, "--inspect-draft")
        self.assertEqual(result["status"], "draft_green")
        self.assertTrue(self.inspect.call_args.kwargs["inspect_draft"])
        self.worker.assert_not_called()
        self.push.assert_not_called()

    def test_head_drift_and_forks_stop_before_work(self):
        self.pr["head"]["sha"] = NEXT
        self.assertEqual(self.invoke(*self.flags)["status"], "head_changed")
        self.pr["head"].update(sha=HEAD, repo=dict(full_name="fork/app"))
        with self.assertRaises(ValueError):
            self.invoke(*self.flags)
        self.worker.assert_not_called()
        self.push.assert_not_called()

    def test_head_changed_during_repair_cannot_receive_patch(self):
        self.build.side_effect = lambda *_: self.pr["head"].update(sha=NEXT) or NEXT
        with self.assertRaises(ValueError):
            self.invoke(*self.flags, "--push")
        self.worker.assert_called_once()
        self.assertFalse((self.out / "intent.json").exists())
        self.push.assert_not_called()

    def test_changed_check_or_local_report_blocks_push(self):
        self.build.side_effect = lambda *_: self.notes[0].update(message="new failure") or NEXT
        with self.assertRaises((ValueError, MonitorError)):
            self.invoke(*self.flags, "--push")
        self.out = self.root / "local"
        def change_report(*args):
            self.report.write_text("changed")
            return NEXT
        self.build.side_effect = change_report
        with self.assertRaises((ValueError, MonitorError)):
            self.invoke(*self.flags[:-2], "--report", str(self.report), "--push")
        self.assertEqual(self.worker.call_count, 2)
        self.push.assert_not_called()

    def test_same_message_moving_to_another_editable_file_blocks_push(self):
        self.build.side_effect = lambda *_: self.notes[0].update(path="other.py") or NEXT
        with patch.dict(PROJECT, editable=["app.py", "other.py"]):
            self.project.write_text(json.dumps(PROJECT))
            with self.assertRaises(ValueError):
                self.invoke(*self.flags, "--push")
        self.build.assert_called_once()
        self.push.assert_not_called()

    def test_only_one_complete_failing_actions_annotation_is_accepted(self):
        target = dict(repository=REPO, head=HEAD, check="unit")
        annotation = lead.annotation(target, ["app.py"])
        self.assertEqual((annotation["check"], annotation["report"]), (13, REPORT))
        for note in (dict(path="smoke.py"), dict(annotation_level="warning"), dict(title="other"),
                     dict(message=""), dict(message="x" * 4001)):
            with patch.dict(self.notes[0], note), self.assertRaises(ValueError):
                lead.annotation(target, ["app.py"])
        for check in (dict(head_sha=NEXT), dict(conclusion="success"), dict(app={"slug": "other"}),
                      dict(output={"annotations_count": 2})):
            with patch.dict(self.check, check), self.assertRaises(ValueError):
                lead.annotation(target, ["app.py"])
        self.notes.append(self.notes[0].copy())
        self.check["output"]["annotations_count"] = 2
        with self.assertRaises(ValueError):
            lead.annotation(target, ["app.py"])
        self.checks.update(total_count=2, check_runs=[self.check, self.check.copy()])
        with self.assertRaises(ValueError):
            lead.annotation(target, ["app.py"])
        self.push.assert_not_called()

    def test_default_or_shared_branch_is_never_a_push_target(self):
        self.meta["default_branch"] = "trunk"
        for branch in ("main", "master", "trunk"):
            self.out = self.root / branch
            self.pr["head"]["ref"] = branch
            with self.subTest(branch=branch), self.assertRaises(ValueError):
                self.invoke(*self.flags, "--push", branch=branch)
        self.build.assert_not_called()
        self.push.assert_not_called()

    def test_timeout_keeps_intent_and_reconciles_without_second_push(self):
        def ambiguous(argv, **kwargs):
            saved = lead.case.read(self.out / "intent.json")
            self.assertEqual((saved["parent"], saved["commit"]), (HEAD, NEXT))
            self.assertIn(REMOTE, argv)
            self.assertIn(f"{NEXT}:refs/heads/{BRANCH}", argv)
            self.assertNotIn("--force", argv)
            raise subprocess.TimeoutExpired(argv, 90)
        self.push.side_effect = ambiguous
        with self.assertRaises(subprocess.TimeoutExpired):
            self.invoke(*self.flags, "--push")
        self.assertEqual(self.invoke(*self.flags, "--push")["status"], "needs_reconciliation")
        self.pr["head"]["sha"] = NEXT
        self.inspect.return_value = dict(state="passed", head=NEXT)
        self.assertEqual(self.invoke(*self.flags, "--push")["status"], "passed")
        self.assertEqual(self.inspect.call_args.args[2], NEXT)
        self.push.assert_called_once()
        self.worker.assert_called_once()


class TemporaryIndexTests(unittest.TestCase):
    def test_commit_uses_only_reviewed_patch_and_preserves_index_worktree_and_ref(self):
        repo = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                                     GIT_AUTHOR_NAME="Fixture", GIT_COMMITTER_NAME="Fixture",
                                     GIT_AUTHOR_EMAIL="fixture@example.invalid",
                                     GIT_COMMITTER_EMAIL="fixture@example.invalid"))
        for var in ("GIT_INDEX_FILE", "GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR"):
            os.environ.pop(var, None)

        def git(*args):
            return subprocess.check_output(["git", "-C", repo, *args]).decode().strip()
        git("init", "-q")
        (repo / "app.py").write_text("print(1)\n")
        (repo / "other").write_text("base\n")
        git("add", "app.py", "other")
        git("commit", "-qm", "Fixture baseline")
        head = git("rev-parse", "HEAD")
        (repo / "other").write_text("staged\n")
        git("add", "other")
        (repo / "app.py").write_text("unstaged\n")
        index = (repo / ".git/index").read_bytes()
        change = b"--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-print(1)\n+print(2)\n"
        new = lead.build_commit(repo, head, change)
        self.assertEqual(git("rev-parse", new + "^"), head)
        self.assertEqual(git("show", new + ":app.py"), "print(2)")
        self.assertEqual(git("show", new + ":other"), "base")
        self.assertEqual(git("rev-parse", "HEAD"), head)
        self.assertEqual((repo / ".git/index").read_bytes(), index)
        self.assertEqual((repo / "app.py").read_text(), "unstaged\n")
        self.assertEqual((repo / "other").read_text(), "staged\n")


if __name__ == "__main__":
    unittest.main()
