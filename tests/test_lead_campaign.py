"""Real disposable Git objects and Benny replay. No external Git, API, model or app."""
import ast
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import lead_campaign as campaign
from lead_pr import MonitorError

REPO, BRANCH = "example/app", "trial/cart"
REMOTE = f"https://github.com/{REPO}.git"
RUN = subprocess.run
PROJECT = dict(repository=REPO, entry="app.py", editable=["app.py"], support=["smoke.py"], tests=["smoke.py"])
RATES = {"red": 2, "blue": 3, "green": 4, "control": 1}


def driver(files, argv, stdin, kind):
    rates = ast.literal_eval(files["app.py"].splitlines()[0].split(" = ")[1])
    text = f"{rates[stdin.strip()]}\n" if argv == ["app.py"] else ""
    return {"exit": 0, "stdout": text, "stderr": ""}


def answer(request, response):
    item = campaign.case.read(request)["data"]["report"]["text"].split()[0]
    old, new = RATES[item], RATES[item] + 4
    records = {
        "triage": dict(kind="bug", gate="open", area="rate", reason="wrong schedule",
                       stdin=item + "\n", control_stdin="control\n", wrong_signal=str(old),
                       expected_stdout=f"{new}\n"),
        "repair": dict(decision="repair", cause="obsolete rate", evidence="wrong tier twice",
                       edits=[dict(path="app.py", old=f"'{item}': {old}", new=f"'{item}': {new}")]),
        "review": dict(decision="approve", evidence="tier updated", risk="no external schedule"),
    }
    campaign.case.save(response, records[request.name.split(".")[0]])


class CampaignTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.original = self.root / "source"
        self.out = self.root / "evidence"
        self.project = self.root / "map.json"
        self.project.write_text(json.dumps(PROJECT))
        self.enterContext(patch.dict(os.environ, GIT_ALLOW_PROTOCOL="file", GIT_CONFIG_GLOBAL=os.devnull,
                                    GIT_AUTHOR_NAME="Tester", GIT_COMMITTER_NAME="Tester",
                                    GIT_AUTHOR_EMAIL="t@example.org", GIT_COMMITTER_EMAIL="t@example.org"))
        self.original.mkdir()
        git = campaign.fix.git
        git(self.original, "init", "-q")
        (self.original / "app.py").write_text(f"rates = {RATES}\nprint(rates[input()])\n")
        (self.original / "smoke.py").write_text("assert 1\n")
        git(self.original, "add", "app.py", "smoke.py")
        git(self.original, "commit", "-qm", "initial")
        git(self.original, "remote", "add", "origin", REMOTE)
        self.initial = self.head = git(self.original, "rev-parse", "HEAD").strip()
        self.pushes, self.reviews = [], []
        self.failures = ["red", "blue"]
        self.check_name = "rates"
        self.timeout = self.accept_timeout = False
        self.api = self.enterContext(patch("lead_fix.github", side_effect=self.read))
        self.enterContext(patch("lead_fix.inspect_pr", side_effect=self.inspect))
        self.enterContext(patch("benny_project.run", side_effect=driver))
        self.worker = self.enterContext(patch("benny_watch.worker", side_effect=answer))
        self.enterContext(patch("subprocess.run", side_effect=self.command))
        self.sleep = self.enterContext(patch("lead_campaign.time")).sleep

    def command(self, argv, **kwargs):
        self.assertEqual(argv[0], "git")
        if "push" not in argv:
            return RUN(argv, **kwargs)
        sha = argv[-1].split(":")[0]
        self.assertEqual(argv[3:], ["push", "--no-follow-tags", REMOTE, f"{sha}:refs/heads/{BRANCH}"])
        self.pushes.append(sha)
        if not self.timeout or self.accept_timeout:
            self.head = sha
            if self.failures:
                self.failures.pop(0)
        if self.timeout:
            raise subprocess.TimeoutExpired(argv, 90)
        return subprocess.CompletedProcess(argv, 0)

    def inspect(self, repo, pr, head, *, inspect_draft):
        self.assertEqual((repo, pr, head, inspect_draft), (REPO, 17, self.head, True))
        return dict(head=head, state="failed" if self.failures else "draft_green")

    def read(self, method, path):
        self.assertEqual(method, "GET")
        root = f"repos/{REPO}"
        if path == root:
            return dict(full_name=REPO, default_branch="main")
        if path == f"{root}/pulls/17":
            return dict(number=17, state="open", draft=True,
                        head=dict(sha=self.head, ref=BRANCH, repo=dict(full_name=REPO)),
                        base=dict(ref="main", repo=dict(full_name=REPO)))
        if path == f"{root}/pulls/17/reviews?per_page=100":
            return self.reviews
        if path == f"{root}/commits/{self.head}/check-runs?per_page=100":
            check = dict(id=101, name=self.check_name, head_sha=self.head, app={"slug": "github-actions"},
                         status="completed", conclusion="failure" if self.failures else "success",
                         output={"annotations_count": 1})
            return dict(total_count=1, check_runs=[check])
        self.assertEqual(path, f"{root}/check-runs/101/annotations?per_page=100")
        return [dict(annotation_level="failure", path="app.py", title="Poteto regression",
                     message=f"{self.failures[0]} rate is too low by four")]

    def marked(self):
        return dict(user={"login": "Tester"}, id=9, state="COMMENTED", commit_id=self.head,
                    body="Poteto regression\r\ngreen rate is too low by four")

    def invoke(self, *flags, count=3, auth=True, push=True, reviewer="tester"):
        args = ["--repository", REPO, "--branch", BRANCH, "--head", self.initial, "--pr", "17",
                "--repo", str(self.original), "--out", str(self.out), "--map", str(self.project),
                "--inspect-draft", "--check", "rates", "--max-pushes", str(count), *flags]
        if reviewer:
            args += ["--reviewer", reviewer]
        if auth:
            args.append("--codex")
        if push:
            args.append("--push")
        return campaign.run(campaign.options(args))

    def test_two_ci_rounds_then_review_and_replay(self):
        first = self.invoke("--polls", "4")
        self.assertEqual((first["status"], first["pushes"]), ("draft_green", 2))
        self.assertEqual(self.sleep.call_count, 2)
        self.assertEqual(self.invoke()["status"], "draft_green")
        self.reviews.append(self.marked())
        last = self.invoke()
        self.assertEqual((last["source"], last["pushes"]), ("review", 3))
        self.assertEqual(self.invoke()["status"], "draft_green")
        self.assertEqual(self.worker.call_count, 9)
        self.assertEqual(len(self.pushes), 3)
        parent = self.initial
        for index, sha in enumerate(self.pushes, 1):
            folder = self.out / f"round-{index:02d}"
            self.assertEqual(campaign.case.read(folder / "intent.json")["parent"], parent)
            self.assertEqual(campaign.fix.git(folder / "checkout", "rev-parse", "HEAD").strip(), parent)
            self.assertEqual(len(list((folder / "monitor").rglob("replayed.json"))), 1)
            parent = sha
        changed = campaign.fix.git(folder / "checkout", "show", f"{sha}:app.py")
        self.assertIn("'red': 6, 'blue': 7, 'green': 8", changed)
        self.assertEqual(campaign.fix.git(self.original, "rev-parse", "HEAD").strip(), self.initial)
        self.assertFalse(campaign.fix.git(self.original, "status", "--porcelain"))

    def test_observe_then_stage_then_explicit_push_preserves_budget(self):
        with self.assertRaises(ValueError):
            self.invoke(auth=False)
        self.assertEqual(self.invoke(auth=False, push=False, count=1)["status"], "failed")
        self.worker.assert_not_called()
        self.assertEqual(self.invoke(push=False, count=1)["status"], "ready_for_review")
        self.assertEqual(self.pushes, [])
        self.assertTrue(self.invoke(count=1)["pushed"])
        self.assertEqual(self.invoke(count=1)["status"], "budget_exhausted")
        with self.assertRaises(MonitorError):
            self.invoke(count=2)
        self.assertEqual(len(self.pushes), 1)
        self.assertEqual(self.worker.call_count, 3)

    def test_push_unknown_never_retried(self):
        self.timeout = True
        for _ in range(2):
            self.assertEqual(self.invoke()["status"], "needs_reconciliation")
        self.assertEqual(len(self.pushes), 1)
        self.assertEqual(self.worker.call_count, 3)

    def test_remote_accepted_timeout_then_human_update(self):
        self.timeout = self.accept_timeout = True
        self.failures = ["red"]
        self.assertEqual(self.invoke()["status"], "needs_reconciliation")
        self.assertEqual(self.invoke()["status"], "draft_green")
        self.head = "a" * 40
        self.assertEqual(self.invoke()["status"], "needs_reconciliation")
        self.assertEqual(len(self.pushes), 1)

    def test_named_check_missing_does_not_count_as_success(self):
        self.failures.clear()
        self.check_name = "other"
        self.reviews.append(self.marked())
        self.assertEqual(self.invoke("--polls", "2")["status"], "pending")
        self.sleep.assert_called_once()
        self.worker.assert_not_called()

    def test_only_one_explicit_authorized_current_review(self):
        self.failures.clear()
        record = self.marked()
        for mutation in (dict(commit_id="b" * 40), dict(user={"login": "outsider"}),
                         dict(body="please fix this"), dict(state="PENDING")):
            self.reviews = [dict(record, **mutation)]
            self.assertEqual(self.invoke()["status"], "draft_green")
        for conflict in (dict(record, id=12), dict(record, state="CHANGES_REQUESTED", commit_id="b"*40)):
            self.reviews = [record, conflict]
            self.assertEqual(self.invoke()["status"], "review_required")
        self.reviews = [record] * 100
        with self.assertRaises(ValueError):
            self.invoke()
        self.worker.assert_not_called()

    def test_review_and_ci_conflict_or_revocation(self):
        self.reviews = [self.marked()]
        self.assertEqual(self.invoke()["status"], "review_required")
        self.failures.clear()
        self.assertEqual(self.invoke(auth=False, push=False)["status"], "review_received")
        original = campaign.fix.build_commit

        def revoke(*args):
            self.reviews.clear()
            return original(*args)

        with patch("lead_fix.build_commit", side_effect=revoke), self.assertRaises(ValueError):
            self.invoke()
        self.assertFalse((self.out / "round-01" / "intent.json").exists())
        self.assertEqual(self.pushes, [])

    def test_stop_and_initial_head_change(self):
        self.head = "d" * 40
        self.assertEqual(self.invoke()["status"], "head_changed")
        (self.out / "STOP").touch()
        self.api.reset_mock()
        self.assertEqual(self.invoke()["status"], "paused")
        self.api.assert_not_called()
        self.worker.assert_not_called()

    def test_post_green_wait_and_stop_before_push(self):
        self.failures.clear()
        self.sleep.side_effect = lambda interval: self.reviews.append(self.marked())
        original = campaign.fix.build_commit

        def pause(*args):
            (self.out / "STOP").touch()
            return original(*args)

        with patch("lead_fix.build_commit", side_effect=pause):
            result = self.invoke("--watch-reviews", "--polls", "3")
        self.sleep.assert_called_once()
        self.assertEqual(result["status"], "paused")
        self.assertEqual(self.pushes, [])
        self.assertFalse((self.out / "round-01" / "intent.json").exists())

    def test_unbound_old_round_or_mismatched_map_rejected(self):
        self.out.mkdir()
        (self.out / "round-01").mkdir()
        with self.assertRaises(ValueError):
            self.invoke()
        self.out = self.root / "other"
        self.project.write_text(json.dumps(dict(PROJECT, repository="someone/else")))
        with self.assertRaises(ValueError):
            self.invoke()
        self.api.assert_not_called()
