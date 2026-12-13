"""Exercise local background intake and all three worker handoffs offline."""
import argparse
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import benny_watch as watch
import benny_intake as intake
import test_benny_case as fixtures


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(TemporaryDirectory()))
        self.inbox = self.tmp / "incoming"
        self.inbox.mkdir()
        self.args = argparse.Namespace(repo=ROOT, out=self.tmp / "out", inbox=self.inbox,
                                       map=ROOT / "examples/feedback/node/project.json",
                                       polls=2, interval=1, limit=3, github=False, codex=False,
                                       publish=None, base="main")

    def test_live_drop_without_worker_or_network(self):
        command = [sys.executable, "-IB", ROOT / "tools/benny_watch.py", "--inbox", self.inbox,
                   "--out", self.args.out, "--map", self.args.map, "--interval", "1", "--polls", "4"]
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as p:
            for _ in range(50):
                if (self.args.out / "listener.lock").exists():
                    break
                time.sleep(0.02)
            self.assertTrue((self.args.out / "listener.lock").exists())
            (self.inbox / "cart.txt").write_text("12 copies cost only $7")
            stdout, stderr = p.communicate(timeout=12)
        self.assertEqual(p.returncode, 0, stderr)
        result = json.loads(stdout)
        self.assertEqual(result["status"], "awaiting_triage")
        self.assertTrue(Path(result["request"]).is_file())

    def test_local_identifiers_preserve_existing_reports(self):
        for name in ("cart.txt", "x"*150 + ".txt"):
            self.assertEqual(intake.inbox_source(name), "local://inbox/" + name)
        names = ("01 反馈.txt", "01反馈.txt", "a b.txt", "x"*151 + ".txt", "x"*245 + ".txt")
        ids = {intake.inbox_source(name) for name in names}
        self.assertEqual(len(ids), len(names))
        for name in names:
            source = intake.inbox_source(name)
            self.assertIn(source, ids)
            self.assertFalse(source.startswith("local://inbox/"))
            intake.normalize("ok", source=source, repo="a/b")
        for name in (".", "..", "", "../bad", "abc/def", "nul\x00"):
            with self.assertRaises(ValueError):
                intake.inbox_source(name)
        with self.assertRaises(ValueError):
            intake.normalize("ok", source="local://inbox/a b.txt", repo="a/b")

    def test_bad_text_does_not_drop_following_reports(self):
        (self.inbox / "00.txt").write_bytes(b"\xff")
        for name in ("01 反馈.txt", "cart.txt"):
            (self.inbox / name).write_text("Broken")
        self.args.polls = 1
        with redirect_stdout(StringIO()) as stream:
            self.assertTrue(watch.watch(self.args))
        results = [json.loads(line) for line in stream.getvalue().splitlines()]
        self.assertEqual([r["status"] for r in results], ["blocked", "awaiting_triage", "awaiting_triage"])
        self.assertNotEqual(results[1]["case"], results[2]["case"])

    def test_inbox_deduplication_and_approval_before_draft(self):
        (self.inbox / "cart.txt").write_text("12 copies cost only $7")
        self.args.codex, self.args.publish = True, "heisenberg0020/pstack_codex"
        editable = "examples/feedback/node/cart.cjs"
        replies = [fixtures.TRIAGE, dict(fixtures.REPAIR, edits=[
            dict(path=editable, old="quantity[0]", new="quantity")]), fixtures.REVIEW]
        def reply(request, response):
            watch.case.save(response, replies.pop(0))
        def observe(files, *_):
            return fixtures.evidence("1\n" if "quantity[0]" in files[editable] else "3\n")
        with patch("benny_watch.worker", side_effect=reply) as agent, patch(
                "benny_case.exercise", side_effect=observe), patch("time.sleep"), patch(
                "benny_draft.run", return_value={"status":"draft_created"}) as draft, redirect_stdout(StringIO()):
            watch.watch(self.args)
            watch.watch(self.args)
        self.assertEqual(agent.call_count, 3)
        draft.assert_called_once()

    def test_github_read_only_and_mismatched_target(self):
        result = subprocess.CompletedProcess([], 0, b'[{"number":3},{"number":4,"pull_request":{}}]')
        with patch("subprocess.run", return_value=result) as get:
            self.assertEqual(list(watch.issues("owner/app")), [["--issue", "3"]])
            self.assertIn("GET", get.call_args.args[0])
        self.args.publish = "other/app"
        with self.assertRaises(ValueError):
            watch.watch(self.args)

    def start_case(self):
        self.args.codex = True
        self.args.replacements = self.args.reworks = 1
        frozen = watch.case.parse(["investigate", "--map", str(self.args.map), "--text", "cart bug",
                                   "--repo", str(ROOT), "--out", str(self.tmp / "cases")])
        return watch.case.create(frozen)

    def test_rework_replays_and_keeps_first_failure(self):
        root = self.start_case()
        editable = "examples/feedback/node/cart.cjs"
        def change(new):
            return dict(fixtures.REPAIR, edits=[dict(path=editable, old="quantity[0]", new=new)])
        responses = [fixtures.TRIAGE, change("quantity.at(0)"), change("quantity"), fixtures.REVIEW]
        def answer(request, response):
            watch.case.save(response, responses.pop(0))
        def exercise(files, *_):
            return fixtures.evidence("3\n" if "Number(quantity)" in files[editable] else "1\n")
        with patch("benny_watch.worker", side_effect=answer) as agent, patch(
                "benny_case.exercise", side_effect=exercise), patch("benny_draft.run") as draft:
            result = watch.handle(self.args, root)
            self.assertEqual(result["status"], "ready_for_review")
            child = Path(result["case"])
            self.assertNotEqual(root, child)
            self.assertEqual(watch.case.read(root / "result.json")["status"], "fix_failed")
            prior = watch.case.read(child / "repair.request.json")["data"]["previous_attempt"]
            self.assertEqual(prior["after"], watch.case.read(root / "after.json"))
            self.assertEqual(prior["proposal"], watch.case.read(root / "repair.json"))
            self.assertTrue(watch.finished(root, 1))
            (child / "replayed.json").unlink()
            self.assertFalse(watch.finished(root, 1))
            self.assertEqual(watch.handle(self.args, root)["status"], "duplicate")
            self.assertTrue(watch.finished(root, 1))
            self.assertEqual(agent.call_count, 4)
            draft.assert_not_called()

    def test_timeout_replacement_survives_restart_and_never_repeats_review_rejection(self):
        root = self.start_case()
        responses = [subprocess.TimeoutExpired("codex", 180), fixtures.TRIAGE,
                     dict(fixtures.REPAIR, edits=[dict(path="examples/feedback/node/cart.cjs",
                                                       old="quantity[0]", new="quantity")]),
                     dict(fixtures.REVIEW, decision="reject")]
        def answer(request, response):
            value = responses.pop(0)
            if isinstance(value, Exception):
                raise value
            watch.case.save(response, value)
        def exercise(files, *_):
            return fixtures.evidence("3\n" if "Number(quantity)" in files["examples/feedback/node/cart.cjs"]
                                     else "1\n")
        with patch("benny_watch.worker", side_effect=answer) as agent, patch(
                "benny_case.exercise", side_effect=exercise):
            self.args.replacements = 0
            for _ in range(2):
                self.assertEqual(watch.handle(self.args, root)["reason"], "worker_budget_exhausted")
            self.assertEqual(agent.call_count, 1)
            self.args.replacements = 1
            self.assertEqual(watch.handle(self.args, root)["status"], "rejected")
            self.assertTrue((root / "triage.1.started").exists())
            self.assertTrue(watch.finished(root, 1))
            self.assertEqual(agent.call_count, 4)
            self.assertFalse((root / "candidate.patch").exists())

    def test_unknown_exit_and_lost_guard_do_not_start_worker(self):
        root = self.start_case()
        def moved():
            raise RuntimeError("new head")
        with patch("benny_watch.worker") as agent:
            with self.assertRaisesRegex(RuntimeError, "new head"):
                watch.handle(self.args, root, guard=moved)
            (root / "triage.started").touch(exist_ok=False)
            self.assertEqual(watch.handle(self.args, root)["reason"], "worker_exit_unknown")
            agent.assert_not_called()

    def test_unsupported_gui_actions_blocked(self):
        from benny_browser import actions
        for step in ({"op":"eval","selector":"#a"}, {"op":"click","selector":"body"},
                     {"op":"click","selector":"#ok","script":"untrusted"}):
            with self.assertRaises(ValueError):
                actions([step])
