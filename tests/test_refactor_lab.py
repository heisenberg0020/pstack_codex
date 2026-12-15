"""Offline Lab replay using a scripted proposal and real git patch application."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_engineering_lab import EXAMPLES, fixture, lab
import lab_bootstrap as boot


class LabReplayTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.repo = fixture(tmp, "python")
        self.out = tmp / "proposal"
        self.spec = tmp / "input.json"
        request = lab.spec_from(EXAMPLES / "python.json")
        request["create"] = ["src/helper.py"]
        self.spec.write_text(json.dumps(request))
        actions = json.loads((EXAMPLES / "python-actions.json").read_text())
        actions[-1]["edits"].append(dict(path="src/helper.py", old="", new="VALUE = 15"))
        script = tmp / "actions.json"
        script.write_text(json.dumps(actions))
        self.enterContext(patch.object(lab, "measure", side_effect=self.measure))
        self.args = ["--repo", str(self.repo), "--input", str(self.spec)]
        self.report = lab.run(lab.options([*self.args, "--out", str(self.out), "--scripted", str(script)]))
        self.assertEqual(self.report["status"], "ready_for_review")
        self.commit = self.report["commit"]
        self.original = boot.checkout(self.repo, self.commit)

    @staticmethod
    def measure(files, libs, project, spec):
        if "sum(map" not in files["calc.py"]:
            return dict(build=dict(exit=1))
        return dict(build=dict(exit=0), tests={"suite": dict(exit=0)},
                    examples=[dict(exit=0, stderr="", stdout=e["expected_stdout"]) for e in spec["examples"]])

    def patched(self):
        return boot.patched(self.repo, self.spec, self.out, self.original, self.commit)

    def test_one_application_per_independent_replay(self):
        with patch.object(subprocess, "run", wraps=subprocess.run) as commands:
            self.patched()
        applications = [c for c in commands.call_args_list if c.args[0][:2] == ["git", "apply"]]
        self.assertEqual(len(applications), 1)
        self.assertEqual(lab.measure.call_count, 4)  # Original + edited, twice.

    def test_full_snapshot_and_standalone_replay(self):
        pristine = self.original.copy()
        files, digest = self.patched()
        self.assertEqual(digest, sha256((self.out / "candidate.patch").read_bytes()).hexdigest())
        self.assertEqual(digest, self.report["patch_sha256"])
        expected = {**pristine, "calc.py": "def total(raw):\n    return sum(map(int, raw.split(',')))\n",
                    "src/helper.py": "VALUE = 15"}
        self.assertEqual(files, expected)
        self.assertEqual(self.original, pristine)
        self.assertNotIn("server.py", self.report["updated"])
        self.assertEqual(lab.digests({k: files[k] for k in self.report["updated"]}), self.report["updated"])
        replay = lab.run(lab.options([*self.args, "--replay", str(self.out)]))
        self.assertEqual(replay, {**self.report, "status": "replay_passed"})
        self.assertFalse(lab.git(self.repo, "status", "--porcelain"))

    def test_rejects_modified_evidence_including_patch_line_endings(self):
        for name in ("candidate.patch", "before.json", "after.json", "round-01/action.json"):
            with self.subTest(name=name):
                path = self.out / name
                raw = path.read_bytes()
                path.write_bytes(raw.replace(b"\n", b"\r\n") if name == "candidate.patch" else raw + b" ")
                with self.assertRaises(ValueError):
                    self.patched()
                path.write_bytes(raw)

    def test_rejects_mismatched_snapshot(self):
        self.original["main.py"] += "# stale\n"
        with self.assertRaises(ValueError):
            self.patched()


class LabBrowserTests(unittest.TestCase):
    def test_browser_entries_start_one_isolated_server_each(self):
        tmp = Path(self.enterContext(TemporaryDirectory())).resolve()
        entry = next((EXAMPLES / "node").glob("server.*"))
        files = {entry.name: entry.read_text()}
        item = dict(entry=entry.name, steps=[dict(op="click", selector="button")])
        self.enterContext(patch("sys.platform", "darwin"))
        self.enterContext(patch("engineering_lab_env.node_binary", return_value=Path("/node")))
        sock = self.enterContext(patch("socket.socket"))
        sock.return_value.__enter__.return_value.getsockname.return_value = ("127.0.0.1", 8123)
        process = self.enterContext(patch.object(boot.qa, "process"))
        process.return_value.__enter__.return_value.poll.return_value = None
        ready = self.enterContext(patch.object(boot.qa, "wait_ready"))
        browser = self.enterContext(patch.object(boot.qa, "run_browser"))
        browser.side_effect = lambda origin, spec, tmp, out, result, timeout: result.update(visits=[], steps=[])
        boot.exercise(boot.discover(files), files, [], tmp / "boot", "", {})
        check = lab.checks._browser(item, files, {}, {}, tmp / "check")
        self.assertEqual(check["exit"], 0)
        self.assertEqual((process.call_count, ready.call_count, browser.call_count), (2, 2, 2))
        for call in process.call_args_list:
            argv, src, env, log = call.args
            self.assertEqual(env["PORT"], "8123")
            self.assertEqual(env["HOME"], env["TMPDIR"])
            self.assertIn(f"LOG={log}", argv)
            self.assertIn('localhost:8123', argv[argv.index("-p") + 1])
            self.assertFalse(src.exists())
        ready.side_effect = boot.qa.Failed("offline")
        self.assertEqual(lab.checks._browser(item, files, {}, {}, tmp / "fail"),
                         dict(exit=1, reason="server_not_ready"))
        self.assertEqual(browser.call_count, 2)


if __name__ == "__main__":
    unittest.main()
