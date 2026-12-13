"""Exercise persistent intake, rechecks, objections and memory without remote access."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import time
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import benny_maintenance as service
import benny_case as case
import engineering_memory as memory
import test_benny_case as fixture


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.out = self.root / "work"
        self.repo = self.root / "app"
        self.repo.mkdir()
        self.inbox = self.root / "inbox"
        self.inbox.mkdir()
        self.config = self.root / "app.json"
        self.original = "n = int(input())\nprint(n-1 if n else 0)\n"
        self.editable = self.repo / "app.py"
        (self.repo / "test.py").write_text("print('OK')\n")
        case.save(self.config, dict(entry="app.py", editable=["app.py"], support=["test.py"],
                                    repository="sample/app", tests=["test.py"]))
        self.git("init", "-q")
        self.commit(self.original)
        self.flags = ["--repo", str(self.repo), "--map", str(self.config), "--out", str(self.out),
                      "--inbox", str(self.inbox), "--limit", "2", "--max-polls", "8"]
        self.worker = self.enterContext(patch("benny_watch.worker", side_effect=self.reply))
        self.execute = self.enterContext(patch("benny_case.exercise", side_effect=self.exercise))

    def git(self, *args):
        return subprocess.check_output(["git", "-c", "user.name=Dev", "-c", "user.email=a@example.org",
                                        "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false",
                                        *args], cwd=self.repo, text=True).strip()

    def commit(self, text):
        self.editable.write_text(text)
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")

    def run_service(self, *flags):
        return service.run(service.parse([*self.flags, *flags]))

    @staticmethod
    def exercise(files, project, plan, *args):
        increment = 1 if "n+1" in files["app.py"] else -1
        return fixture.evidence(str(int(plan["stdin"]) + increment) + "\n")

    @staticmethod
    def reply(request, response):
        packet = case.read(request)["data"]
        n = 9 if "nine" in packet["report"]["text"] else 2
        triage = dict(fixture.TRIAGE, stdin=f"{n}\n", wrong_signal=f"{n-1}\n", expected_stdout=f"{n+1}\n")
        case.save(response, dict(triage=triage, repair=fixture.REPAIR, review=fixture.REVIEW)[response.stem])

    def reports(self):
        (self.inbox / "one.txt").write_text("increment two")
        (self.inbox / "two.txt").write_text("increment nine")

    def test_cross_symptom_hint_before_any_repairs_does_not_merge_disagreeing_fixes(self):
        self.reports()
        phases = []

        def reply(request, response):
            phases.append(response.stem)
            if len(phases) == 3:
                lead, = case.read(self.out / "hypotheses.json").values()
                self.assertEqual((lead["status"], lead["rule"]), ("candidate", "integer_delta"))
                self.assertEqual(list(lead["outcomes"].values()), ["awaiting_repair"] * 2)
                self.assertFalse(list(self.out.rglob("repair.json")))
            if phases.count("repair") == 2 and response.stem == "repair":
                edit = dict(path="app.py", old="n-1", new="(n+1)")
                case.save(response, dict(fixture.REPAIR, edits=[edit]))
            else:
                self.reply(request, response)

        self.worker.side_effect = reply
        result = self.run_service("--codex")
        self.assertEqual(phases, ["triage", "triage", "repair", "review", "repair", "review"])
        self.assertEqual((result["groups"], result["hypotheses"]), (2, 1))
        lead, = case.read(self.out / "hypotheses.json").values()
        self.assertEqual(lead["status"], "different_fixes")

    def test_same_input_from_two_sources_does_not_corroborate_a_hint(self):
        self.reports()
        (self.inbox / "two.txt").write_text("two also fails after restart")
        result = self.run_service("--codex")
        self.assertEqual((result["groups"], result["hypotheses"]), (1, 0))

    def test_local_cases_keep_progress_when_issue_listing_errors(self):
        self.reports()
        with patch("benny_watch.issues", side_effect=ValueError("unavailable")):
            result = self.run_service("--github", "--codex")
        self.assertEqual((result["errors"], result["regressions"]), (["ValueError"], 2))
        lead, = case.read(self.out / "hypotheses.json").values()
        self.assertEqual(lead["status"], "shared_fix")

    def test_commit_and_control_bound_signals_for_node_python_and_truncation(self):
        folder = self.out
        folder.mkdir()

        def get(driver, file, trace="", control="0", commit="a" * 40):
            project = {"driver": driver, "editable": [file]}
            case.save(folder / "case.json", dict(project=project, commit=commit))
            case.save(folder / "triage.json", dict(fixture.TRIAGE, expected_stdout="101"))
            observation = fixture.evidence("1", control)
            for entry in observation["symptom"]:
                entry.update(exit=int(bool(trace)), stderr=trace)
            case.save(folder / "before.json", observation)
            return service.symptom_signal(folder)

        node = "TypeError: undefined\n    at queue (player.js:42:8)\n"
        py = '  File "app.py", line 27, in play\nIndexError: missing track\n'
        self.assertEqual(get("node", "player.js", node)["rule"], "same_exception_site")
        self.assertEqual(get("python", "app.py", py)["rule"], "same_exception_site")
        self.assertIsNone(get("node", "other.js", node))
        self.assertNotEqual(get("node", "player.js", node)["group"],
                            get("node", "player.js", node.replace(":42:", ":41:"))["group"])
        prefix = get("node", "player.js")
        self.assertEqual(prefix["rule"], "integer_prefix")
        self.assertNotEqual(prefix["group"], get("node", "player.js", control="1")["group"])
        self.assertNotEqual(prefix["group"], get("node", "player.js", commit="b" * 40)["group"])

    def test_live_inbox_and_restart_use_one_persistent_budget(self):
        command = [sys.executable, "-IB", service.__file__, *self.flags, "--interval", "1",
                   "--max-seconds", "60"]
        with subprocess.Popen([*command, "--polls", "8"], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as proc:
            try:
                def wait_for_reports(n):
                    limit = time.monotonic() + 12
                    while time.monotonic() < limit and proc.poll() is None:
                        path = self.out / "latest.json"
                        if path.exists() and case.read(path)["reports"] == n:
                            return
                        time.sleep(0.05)
                    self.fail("Did not see live arrival")

                wait_for_reports(0)
                self.reports()
                wait_for_reports(2)
                (self.out / "STOP").touch()
                response, errors = proc.communicate(timeout=10)
            finally:
                if proc.poll() is None:
                    proc.kill()
        self.assertEqual(proc.returncode, 0, errors)
        paused = json.loads(response)
        self.assertEqual(paused["status"], "paused")
        (self.out / "STOP").unlink()
        resumed = json.loads(subprocess.check_output(command, timeout=15))
        self.assertEqual((resumed["polls"], resumed["reports"]), (paused["polls"] + 1, 2))
        self.assertEqual(len(list(self.out.rglob("triage.request.json"))), 2)
        self.assertFalse(list(self.out.rglob("repair.json")))

    def test_deadline_survives_downtime_and_cannot_be_extended(self):
        with patch("benny_maintenance.time.time", return_value=100):
            self.run_service("--max-seconds", "50")
        with patch("benny_maintenance.time.time", return_value=150):
            self.assertEqual(self.run_service("--max-seconds", "50"),
                             {"status": "deadline_reached", "polls": 1})
            with self.assertRaises(RuntimeError):
                self.run_service("--max-seconds", "60")

    def test_restore_recheck_and_coalesce_only_after_verified_recurrence(self):
        self.reports()
        result = self.run_service("--codex")
        self.assertEqual((result["reports"], result["regressions"], result["groups"]), (2, 2, 1))
        self.assertEqual(self.worker.call_count, 6)
        self.commit(self.original.replace("n-1", "n+1"))
        self.assertEqual(self.run_service()["followups"], 0)
        self.commit(self.original)
        self.assertEqual(self.run_service()["followups"], 1)
        item, = case.read(self.out / "followups.json")
        self.assertEqual(len(item["symptoms"]), 2)
        self.assertEqual(item["status"], "ready_for_review")
        self.git("apply", "--check", item["patch"])
        self.execute.reset_mock()
        self.run_service("--codex")
        self.execute.assert_not_called()
        self.assertEqual(self.worker.call_count, 6)
        Path(item["patch"]).write_text("changed")
        self.run_service()
        self.assertNotIn("patch", case.read(self.out / "followups.json")[0])
        self.assertFalse(self.git("status", "--porcelain"))

    def test_changed_case_does_not_prevent_other_regression_checks(self):
        self.reports()
        self.run_service("--codex")
        next((self.out / "cases").glob("*/triage.json")).write_text("{}")
        self.commit(self.original.replace("n-1", "n+1"))
        self.assertEqual(self.run_service()["unverified"], 1)
        rows = case.read(self.out / "maintenance.json")["regressions"].values()
        self.assertEqual({r["status"] for r in rows}, {"unverified", "resolved"})

    def test_budget_defers_new_reports_but_does_not_starve_existing_cases(self):
        self.reports()
        self.run_service()
        (self.inbox / "aaa.txt").write_text("another problem")
        result = self.run_service("--codex")
        self.assertEqual((result["deferred"], result["regressions"]), (1, 2))
        (self.out / "STOP").touch()
        self.assertEqual(self.run_service(), {"status": "paused", "polls": 2})
        with self.assertRaises(RuntimeError):
            self.run_service("--limit", "3")

    def test_pending_case_cannot_reuse_old_answers_after_checkout_moves(self):
        self.reports()
        self.run_service()
        self.commit(self.original + "# changed\n")
        self.assertEqual(self.run_service("--codex")["blocked"], 2)
        self.worker.assert_not_called()

    def test_github_terminal_cache_refreshes_when_issue_changes(self):
        issue = dict(number=21, state="open", title="Bug", updated_at="date1",
                     html_url="https://github.com/sample/app/issues/21", assignees=[{"login": "owner"}])
        def items(repo, versions):
            versions["21"] = case.fingerprint(issue)
            yield ["--issue", "21"]
        with patch("benny_watch.issues", side_effect=items), patch(
                "benny_case.fetch_issue", side_effect=lambda *_: json.dumps(issue)) as fetch:
            self.run_service("--github")
            fetch.reset_mock()
            self.run_service("--github")
            fetch.assert_not_called()
            issue["updated_at"] = "date2"
            self.run_service("--github")
            fetch.assert_called_once()

    def test_marked_review_does_not_allow_a_new_vote_on_a_rejected_patch(self):
        args = service.parse([*self.flags, "--codex", "--reworks", "2"])
        args.revise_review = True
        root = case.create(case.parse(["investigate", "--repo", str(self.repo), "--map", str(self.config),
                                       "--text", "increment two", "--out", str(self.out / "cases")]))
        rejection = dict(fixture.REVIEW, decision="reject", evidence="range error")
        wrong = dict(fixture.REPAIR, edits=[dict(path="app.py", old="n-1", new="n-2")])
        answers = [fixture.TRIAGE, fixture.REPAIR, rejection, wrong, fixture.REPAIR]
        self.worker.side_effect = lambda req, res: case.save(res, answers.pop(0))
        self.assertEqual(service.watch.handle(args, root)["status"], "unchanged_rejection")
        self.assertEqual(self.worker.call_count, 5)
        self.assertFalse(list(self.out.rglob("candidate.patch")))


class OutcomeTests(unittest.TestCase):
    def test_bound_scope_deduplication_privacy_and_landed_head(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        db = root / "history.sqlite"
        task = dict(repo="one", kind="pr", id="PR", head="a"*40, input="sensitive")
        for _ in range(2):
            memory.learn(db, task, {"status": "passed", "head": "b"*40, "report": "sensitive"})
        result, = memory.recall(db, task)["recent"]
        self.assertEqual(result["revision"], "b"*40)
        self.assertFalse(memory.recall(db, dict(task, repo="other"))["recent"])
        self.assertNotIn(b"sensitive", db.read_bytes())
        qa = dict(task, kind="qa", map_sha256="c"*64)
        memory.learn(db, qa, {"status": "failed"})
        self.assertTrue(memory.recall(db, qa)["repeat_qa"])
        self.assertFalse(memory.recall(db, dict(qa, map_sha256="d"*64))["repeat_qa"])
        memory.learn(db, qa, {"status": "passed"})
        self.assertFalse(memory.recall(db, qa)["repeat_qa"])
        with patch.object(sys, "argv", ["memory", "forget", "--memory", str(db), "--repo", "one"]):
            self.assertEqual(memory.main()["removed"], 3)
        self.assertFalse(memory.recall(db, qa)["recent"])
