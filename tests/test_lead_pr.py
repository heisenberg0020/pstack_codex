"""Exercise the PR monitor and local Benny handoff without network or Git writes."""
from contextlib import redirect_stderr, redirect_stdout
import fcntl
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import lead_pr
from benny_reason import AwaitingAnswer, reason


REPO = "operator/example"
HEAD = "a1" * 20
OTHER_HEAD = "b2" * 20
PROJECT = dict(repository=REPO, entry="app.py", editable=["app.py"], support=["test_app.py"],
               tests=["-m", "unittest", "test_app"])
REPORT = f"PR #17 (https://github.com/{REPO.upper()}/pull/17) fails for inputs with spaces.\n"


def observation(state, head=HEAD):
    return dict(state=state, head=head, reason=f"fixture_{state}")


class LeadPRTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.out = self.root / "monitor"
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.project = self.root / "project.json"
        self.project.write_text(json.dumps(PROJECT))
        self.report = self.root / "failure.txt"
        self.report.write_text(REPORT)
        self.argv = ["--repository", REPO.upper(), "--pr", "17", "--head", HEAD.upper(), "--out", str(self.out)]
        self.repair = ["--failure-report", str(self.report), "--map", str(self.project),
                       "--repo", str(self.repo), "--codex"]
        self.github = self.enterContext(patch("lead_pr.inspect_pr", return_value=observation("failed")))
        self.git = self.enterContext(patch("lead_pr.case.git", side_effect=self.fake_git))
        self.handle = self.enterContext(patch("lead_pr.benny_watch.handle", side_effect=self.ready))

    def fake_git(self, repo, *args):
        self.assertEqual(repo, self.repo)
        if args == ("rev-parse", "--show-toplevel"):
            return f"{self.repo}\n"
        if args == ("rev-parse", "HEAD"):
            return HEAD + "\n"
        self.fail(f"Unexpected Git call {args}")

    def ready(self, args, folder, *, guard):
        self.assertTrue(args.codex)
        self.assertIsNone(args.publish)
        self.assertEqual((args.reworks, args.replacements), (1, 2))
        frozen = json.loads((folder / "case.json").read_text())
        self.assertEqual(frozen["commit"], HEAD)
        self.assertEqual(frozen["report"]["text"], REPORT)
        self.assertEqual(frozen["report"]["source"], f"local://lead-pr/17/{HEAD}")
        self.assertEqual(frozen["report"]["target_pr"], f"https://github.com/{REPO}/pull/17")
        self.assertEqual((frozen["report"]["gate"], frozen["report"]["refs"]), ("open", []))
        guard()
        guard()
        corrected = folder.parent / "reworks" / "1" / folder.name
        corrected.mkdir(parents=True, exist_ok=True)
        (corrected / "replayed.json").write_text(json.dumps(dict(proof="fixture-proof")))
        return dict(status="ready_for_review", case=str(corrected), proof="fixture-proof")

    def run_monitor(self, *extra):
        return lead_pr.run(lead_pr.parse([*self.argv, *extra]))

    def history(self):
        return [json.loads(line) for line in (self.out / "observations.jsonl").read_text().splitlines()]

    def case_args(self, *inputs, source=f"local://lead-pr/17/{HEAD}"):
        return lead_pr.case.parse(["investigate", *inputs, "--source", source,
                                   "--out", str(self.out), "--map", str(self.project), "--repo", str(self.repo)])

    def test_pending_poll_then_resume_same_identity(self):
        self.github.side_effect = [observation("pending"), observation("pending"), observation("passed")]
        with patch("lead_pr.time.sleep") as pause:
            self.assertEqual(self.run_monitor("--polls", "2")["observation"]["state"], "pending")
            self.assertEqual(self.run_monitor("--polls", "4")["observation"]["state"], "passed")
        pause.assert_called_once_with(60)
        self.assertEqual([entry["observation"]["state"] for entry in self.history()],
                         ["pending", "pending", "passed"])
        self.assertEqual([call.args for call in self.github.call_args_list], [(REPO, 17, HEAD)] * 3)
        self.assertEqual(json.loads((self.out / "target.json").read_text()),
                         dict(repository=REPO, pr=17, head=HEAD))
        self.handle.assert_not_called()
        self.git.assert_not_called()

    def test_cannot_reuse_monitor_with_different_target_or_concurrently(self):
        self.run_monitor()
        self.github.reset_mock()
        for option, value in [("--repository", "other/example"), ("--pr", "18"), ("--head", OTHER_HEAD)]:
            with self.subTest(option=option), self.assertRaises(lead_pr.MonitorError):
                self.run_monitor(option, value)
        with (self.out / "monitor.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(lead_pr.MonitorError):
                self.run_monitor()
        self.github.assert_not_called()

    def test_monitor_only_and_nonfailure_do_not_read_report_or_case(self):
        self.assertIsNone(self.run_monitor()["local"])
        self.report.unlink()
        for state in ("passed", "review_required", "blocked", "closed", "merged"):
            with self.subTest(state=state):
                self.github.return_value = observation(state)
                self.assertIsNone(self.run_monitor(*self.repair)["local"])
        self.handle.assert_not_called()
        self.git.assert_not_called()

    def test_authorization_wait_never_dispatches_a_repair(self):
        self.github.side_effect = [dict(observation("pending"), reason="action_required"), observation("passed")]
        with patch("lead_pr.time.sleep"):
            result = self.run_monitor("--run-id", "71", "--polls", "2", *self.repair)
        self.assertEqual(result["observation"]["state"], "passed")
        self.assertEqual([call.kwargs["run_id"] for call in self.github.call_args_list], [71, 71])
        self.handle.assert_not_called()
        for args in [(), ("--run-id", "72")]:
            with self.assertRaises(lead_pr.MonitorError):
                self.run_monitor(*args)

    def test_handoff_keeps_local_proposal_github_failure_and_replay_distinct(self):
        result = self.run_monitor(*self.repair, "--reworks", "1", "--replacements", "2")
        self.assertEqual(result["observation"]["state"], "failed")
        local = result["local"]
        self.assertEqual((local["status"], local["proposal_recheck"]), ("ready_for_review", "passed"))
        self.assertTrue(local["case"].startswith("cases/reworks/1/"))
        self.assertEqual(json.loads((self.out / "local_result.json").read_text()), local)
        self.assertEqual([entry["phase"] for entry in self.history()], ["poll"] + ["repair_guard"] * 4)
        self.assertNotIn(REPORT.strip(), json.dumps(result))

    def test_target_pr_context_cannot_be_inferred_from_local_source_or_report(self):
        args = self.case_args("--text", REPORT)
        folder = lead_pr.case.create(args)
        report = lead_pr.case.read(folder / "case.json")["report"]
        self.assertNotIn("target_pr", report)
        self.assertEqual(report["gate"], "verify_only")
        for args, number in [
            (self.case_args("--text", REPORT, source=f"local://lead-pr/17/{OTHER_HEAD}"), 17),
            (self.case_args("--text", REPORT, source=f"local://lead-pr/18/{HEAD}"), 17),
            (self.case_args("--text", REPORT, source="local://chat"), 17),
            (self.case_args("--input", str(self.report)), 17),
            (self.case_args("--event", str(self.report)), 17),
            (self.case_args("--issue", "17"), 17),
            (self.case_args("--text", REPORT), True),
        ]:
            with self.subTest(number=number, source=args.source), self.assertRaises(ValueError):
                lead_pr.case.create(args, target_pr=number)

    def test_target_pr_leaves_other_pull_and_commit_references_for_verification(self):
        text = (REPORT + f"See PR #18, https://github.com/{REPO}/commit/{OTHER_HEAD}, "
                f"https://github.com/{REPO}/pull/17/commits/{OTHER_HEAD}, "
                "and https://github.com/other/example/pull/17.\n")
        folder = lead_pr.case.create(self.case_args("--text", text), target_pr=17)
        result = lead_pr.case.process(lead_pr.case.parse(["continue", str(folder)]))
        self.assertEqual(result["status"], "verify_only")
        self.assertEqual(set(result["refs"]), {
            f"https://github.com/{REPO}/pull/18", f"https://github.com/{REPO}/commit/{OTHER_HEAD}",
            f"https://github.com/{REPO}/pull/17/commits/{OTHER_HEAD}",
            "https://github.com/other/example/pull/17",
        })
        self.assertEqual(lead_pr.case.read(folder / "case.json")["report"]["text"], text)

    def test_worker_roles_receive_target_pr_guidance_only_for_bound_report(self):
        args = self.case_args("--text", REPORT)
        for target, scoped in [(None, False), (17, True)]:
            folder = lead_pr.case.create(args, target_pr=target)
            report = lead_pr.case.read(folder / "case.json")["report"]
            for stage in ("triage", "repair", "review"):
                with self.subTest(stage=stage, scoped=scoped), self.assertRaises(AwaitingAnswer):
                    reason(folder, stage, dict(report=report, project=PROJECT))
                packet = lead_pr.case.read(folder / f"{stage}.request.json")
                self.assertEqual("data.report.target_pr" in packet["instructions"], scoped)
                if scoped:
                    self.assertIn("target PR already contains a fix", packet["instructions"])
                    self.assertIn("Honor ownership", packet["instructions"])

    def test_triage_can_stop_a_bound_target_for_ownership_or_existing_fix(self):
        for gate in ("owned", "verify_only"):
            with self.subTest(gate=gate):
                args = self.case_args("--text", REPORT + f"Fixture case {gate}.")
                folder = lead_pr.case.create(args, target_pr=17)
                run = lead_pr.case.parse(["continue", str(folder)])
                packet = lead_pr.case.read(folder / "case.json")
                context = dict(report=packet["report"], project=PROJECT)
                with patch("lead_pr.case.unchanged"), patch("lead_pr.case.context", return_value=context):
                    self.assertEqual(lead_pr.case.process(run)["status"], "awaiting_triage")
                    reply = dict(kind="bug", gate=gate, area="", reason="Fixture evidence", stdin="",
                                 wrong_signal="", expected_stdout="", control_stdin="")
                    (folder / "triage.json").write_text(json.dumps(reply))
                    self.assertEqual(lead_pr.case.process(run)["status"], gate)

    def test_inspection_guard_refuses_remote_changes_before_create(self):
        for changed in (observation("passed"), observation("failed", OTHER_HEAD), observation("review_required")):
            with self.subTest(changed=changed), self.assertRaises(lead_pr.MonitorError):
                self.github.side_effect = [observation("failed"), changed]
                self.run_monitor(*self.repair)
        self.handle.assert_not_called()
        self.git.assert_not_called()
        self.assertFalse((self.out / "cases").exists())

    def test_guard_reads_local_head_and_map_before_and_during_worker(self):
        def mutate_map_then_check(args, folder, *, guard):
            self.project.write_text(json.dumps(dict(PROJECT, repository="other/example")))
            guard()

        def move_head_then_check(args, folder, *, guard):
            self.git.side_effect = lambda repo, *git_args: (
                OTHER_HEAD + "\n" if git_args == ("rev-parse", "HEAD") else self.fake_git(repo, *git_args))
            guard()

        for setup in (mutate_map_then_check, move_head_then_check):
            with self.subTest(mutation=setup.__name__), self.assertRaises(lead_pr.MonitorError):
                self.project.write_text(json.dumps(PROJECT))
                self.git.side_effect = self.fake_git
                self.handle.side_effect = setup
                self.run_monitor(*self.repair)
        self.assertFalse((self.out / "local_result.json").exists())

    def test_existing_repair_authorization_does_not_accept_changed_report(self):
        self.run_monitor(*self.repair, "--reworks", "1", "--replacements", "2")
        self.report.write_text("Different scope")
        with self.assertRaises(lead_pr.MonitorError):
            self.run_monitor(*self.repair)
        self.handle.assert_called_once()

    def test_worker_exhaustion_is_a_local_result(self):
        self.handle.side_effect = lambda args, folder, guard: dict(
            status="blocked", case=str(folder), reason="worker_budget_exhausted", stage="awaiting_triage")
        result = self.run_monitor(*self.repair)
        self.assertEqual(result["observation"]["state"], "failed")
        self.assertEqual(result["local"]["reason"], "worker_budget_exhausted")
        self.assertEqual(result["local"]["stage"], "awaiting_triage")
        self.assertIsNone(result["local"]["proposal_recheck"])
        self.assertEqual(self.handle.call_args.args[0].reworks, 0)
        self.assertEqual(self.handle.call_args.args[0].replacements, 0)

    def test_ready_proposal_needs_matching_replay_proof(self):
        def proposal(args, folder, *, guard):
            previous = dict(status="ready_for_review", proof="fixture-proof")
            (folder / "replayed.json").write_text(json.dumps(dict(proof="wrong-proof")))
            return dict(status="duplicate", case=str(folder), previous=previous)

        self.handle.side_effect = proposal
        with self.assertRaises(lead_pr.MonitorError):
            self.run_monitor(*self.repair)
        self.assertFalse((self.out / "local_result.json").exists())

    def test_cli_status_and_exit_codes(self):
        with redirect_stdout(StringIO()) as stdout:
            self.assertEqual(lead_pr.main(self.argv), 0)
        self.assertEqual(json.loads(stdout.getvalue())["observation"]["state"], "failed")
        self.github.side_effect = lead_pr.InspectionError("GitHub PR query failed")
        with redirect_stderr(StringIO()) as stderr:
            self.assertEqual(lead_pr.main(self.argv), 1)
        self.assertEqual(json.loads(stderr.getvalue())["status"], "error")
        self.assertEqual(self.history()[-1]["error"], "github_query_failed")
        for invalid in (["--codex"], ["--reworks", "1"], ["--polls", "1441"], ["--interval", "29"]):
            with self.subTest(invalid=invalid), redirect_stderr(StringIO()), self.assertRaises(SystemExit) as exc:
                lead_pr.main([*self.argv, *invalid])
            self.assertEqual(exc.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
