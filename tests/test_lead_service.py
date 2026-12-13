"""Exercise the service with real local Git snapshots and no model or network."""
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import lead_service as service
from lead_pr import MonitorError

CLI = [sys.executable, "-IB", ROOT / "tools/lead_service.py"]
PROJECT = dict(repository="example/app", entry="app.py", editable=["app.py"],
               support=["smoke.py"], tests=["smoke.py"])


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.repo = self.root / "app"
        self.repo.mkdir()
        self.plan = self.root / "plan.json"
        self.out = self.root / "service"
        self.source = self.root / "task.json"
        self.until = datetime.now(UTC) + timedelta(hours=1)
        self.enterContext(patch.dict(os.environ, GIT_ALLOW_PROTOCOL="file", GIT_CONFIG_GLOBAL=os.devnull,
                                    GIT_AUTHOR_NAME="Tester", GIT_COMMITTER_NAME="Tester",
                                    GIT_AUTHOR_EMAIL="t@example.org", GIT_COMMITTER_EMAIL="t@example.org"))
        git = service.lead.case.git
        git(self.repo, "init", "-q")
        (self.repo / "app.py").write_text("print(input())\n")
        (self.repo / "smoke.py").write_text("assert 1\n")
        git(self.repo, "add", "app.py", "smoke.py")
        git(self.repo, "commit", "-qm", "example")
        self.head = git(self.repo, "rev-parse", "HEAD").strip()
        self.plan.write_text('{"tasks":[]}')
        (self.root / "map.json").write_text(json.dumps(PROJECT))
        (self.root / "report.txt").write_text("Could not print an order. Please investigate.")
        (self.root / "known.txt").write_text("PR #9 already addresses this issue.")

    def task(self, name, report="known.txt"):
        return dict(kind="feedback", id=name, head=self.head, repo="app", map="map.json", input=report)

    def add(self, *tasks):
        self.source.write_text(json.dumps(dict(tasks=tasks)))
        return service.enqueue(self.plan, self.source)

    def args(self, *more, maximum=6, polls=1, total=12, until=None):
        return ["run", "--repo", str(self.repo), "--plan", str(self.plan), "--out", str(self.out),
                "--until", (until or self.until).isoformat(), "--max-tasks", str(maximum),
                "--polls", str(polls), "--max-polls", str(total), *more]

    def invoke(self, *more, **options):
        return service.run(service.parse(self.args(*more, **options)))

    def subprocess_call(self, *args):
        p = subprocess.run([*CLI, *args], check=True, text=True, capture_output=True, timeout=30)
        return json.loads(p.stdout)

    def test_real_process_restarts_new_task_and_manual_handoff(self):
        command = self.args("--memory", str(self.root / "memory.sqlite"))
        self.assertEqual(self.subprocess_call(*command)["tasks"], {})
        self.source.write_text(json.dumps(self.task("new", "report.txt")))
        add = ["enqueue", "--plan", self.plan, "--input", self.source]
        self.assertEqual(self.subprocess_call(*add)["added"], 1)
        self.assertEqual(self.subprocess_call(*add)["added"], 0)
        waiting = self.subprocess_call(*command)
        self.assertEqual(waiting["tasks"], {"new": "awaiting_triage"})
        self.assertEqual(self.subprocess_call(*command)["dispatches"], 1)
        self.add(self.task("other"))
        later = self.subprocess_call(*command)
        self.assertEqual(later["dispatches"], 2)
        self.assertEqual(later["tasks"], {"new": "awaiting_triage", "other": "verify_only"})
        request, = (self.out / "queue/new/cases").rglob("triage.request.json")
        data = json.loads(request.read_bytes())["data"]
        self.assertEqual(data["sources"]["app.py"], "print(input())\n")
        response = dict(kind="needs_info", gate="open", area="CLI", reason="missing input",
                        stdin="", wrong_signal="", expected_stdout="", control_stdin="")
        (request.parent / "triage.json").write_text(json.dumps(response))
        done = self.subprocess_call(*command)
        self.assertEqual(done["tasks"]["new"], "needs_info")
        self.assertEqual((done["polls"], done["dispatches"]), (5, 3))
        self.assertTrue((self.root / "memory.sqlite").is_file())
        self.assertFalse(service.lead.case.git(self.repo, "status", "--porcelain"))

    def test_append_during_running_service(self):
        def add(_):
            self.add(self.task("later"))
        with patch("lead_service.time.sleep", side_effect=add):
            result = self.invoke(polls=3)
        self.assertEqual((result["polls"], result["dispatches"]), (3, 1))
        self.assertEqual(result["tasks"], {"later": "verify_only"})

    def test_budget_stops_within_sweep_and_cannot_expand_on_restart(self):
        self.add(*(self.task(n) for n in ("a", "b", "c")))
        result = self.invoke(maximum=2)
        self.assertEqual(result["status"], "task_budget_exhausted")
        self.assertEqual(result["dispatches"], 2)
        self.assertEqual(result["tasks"], {"a": "verify_only", "b": "verify_only", "c": "deferred"})
        self.assertEqual(self.invoke(maximum=2), result)
        self.assertFalse((self.out / "queue/c").exists())
        with self.assertRaises(MonitorError):
            self.invoke(maximum=3)
        with self.assertRaises(MonitorError):
            self.invoke("--codex", maximum=2)

    def test_stop_or_deadline_blocks_next_worker_in_same_sweep(self):
        original = service.lead.execute
        for reason in ("paused", "deadline_reached"):
            self.out = self.root / reason
            self.add(self.task("a"), self.task("b"))
            instant = self.until.timestamp() - 100

            def finish(*args):
                nonlocal instant
                result = original(*args)
                if reason == "paused":
                    (self.out / "STOP").touch()
                else:
                    instant = self.until.timestamp()
                return result

            with patch("lead_service.time.time", side_effect=lambda: instant), patch.object(
                    service.lead, "execute", side_effect=finish) as worker:
                result = self.invoke()
                self.assertEqual(result["status"], reason)
                self.assertEqual(result["tasks"]["b"], "deferred")
                worker.assert_called_once()
                self.assertEqual(self.invoke()["dispatches"], 1)
            if reason == "paused":
                (self.out / "STOP").unlink()
                self.assertEqual(self.invoke()["tasks"]["b"], "verify_only")

    def test_poll_budget_persists_while_idle(self):
        self.assertEqual(self.invoke(total=2)["status"], "yielded")
        self.assertEqual(self.invoke(total=2)["status"], "poll_budget_exhausted")
        self.add(self.task("too_late"))
        self.assertEqual(self.invoke(total=2)["dispatches"], 0)

    def test_deadline_requires_timezone_and_applies_before_first_poll(self):
        self.add(self.task("late"))
        with self.assertRaises(ValueError):
            self.invoke(until=self.until.replace(tzinfo=None))
        result = self.invoke(until=datetime.now(UTC) - timedelta(seconds=5))
        self.assertEqual(result["status"], "deadline_reached")
        self.assertEqual((result["polls"], result["dispatches"]), (0, 0))

    def test_conflicting_enqueue_and_changed_inputs_are_rejected(self):
        self.add(self.task("one"))
        original = self.plan.read_bytes()
        with self.assertRaises(ValueError):
            self.add(self.task("one", "report.txt"))
        self.assertEqual(self.plan.read_bytes(), original)
        self.invoke()
        (self.root / "known.txt").write_text("changed")
        with self.assertRaises(ValueError):
            self.invoke()
        self.plan.write_text('{"tasks":[]}')
        with self.assertRaises(ValueError):
            self.invoke()

    def test_refuse_other_projects_and_unauthorized_github(self):
        self.add(dict(self.task("foreign"), repo="."))
        with self.assertRaises(ValueError):
            self.invoke()
        self.plan.write_text('{"tasks":[]}')
        self.add(dict(kind="pr", repository="example/app", id="check", pr=8,
                      head=self.head, branch="trial"))
        with patch.object(service.lead, "execute") as worker:
            with self.assertRaises(ValueError):
                self.invoke()
            worker.assert_not_called()

    def test_interrupted_dispatch_not_reissued_and_missing_ledger_rejected(self):
        self.add(self.task("a"))
        with patch.object(service.lead, "execute", side_effect=RuntimeError("interrupted")) as job:
            with self.assertRaises(RuntimeError):
                self.invoke()
            result = self.invoke()
            self.assertEqual(result["status"], "needs_reconciliation")
            self.assertEqual(result["active"], ["a"])
            job.assert_called_once()
        (self.out / "service.json").unlink()
        with self.assertRaises(ValueError):
            self.invoke()

    def test_exclusive_lock(self):
        self.out.mkdir()
        with service.locked(self.out / "service.lock"), self.assertRaises(BlockingIOError):
            self.invoke()
