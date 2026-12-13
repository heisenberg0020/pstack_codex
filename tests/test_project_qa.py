"""Exercise project QA via the public CLI in disposable, local Git repositories."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "examples/project-qa"
QA = ROOT / "tools/project_qa.py"


class ProjectQA(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / "checkout"
        shutil.copytree(APP, self.repo / "examples/project-qa")
        self.git("init", "-q")
        self.git("add", ".")
        self.git("-c", "user.name=QA", "-c", "user.email=qa@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")
        self.commit = self.git("rev-parse", "HEAD").strip()
        self.plan = json.loads((APP / "sqlite.json").read_bytes())

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, text=True)

    def invoke(self, plan, status, name="run", *args):
        config = self.root / f"{name}.json"
        config.write_text(json.dumps(plan))
        out = self.root / name
        result = subprocess.run(
            [sys.executable, "-IB", QA, "--repo", self.repo, "--out", out, "--map", config, *args],
            capture_output=True, text=True, timeout=35, env=dict(os.environ, PROJECT_QA_SECRET="must not leak"))
        report = json.loads(result.stdout)
        logs = [p.read_text(errors="replace") for p in out.glob("*.log")]
        if any("sandbox_apply: Operation not permitted" in log for log in logs):
            self.skipTest("The host blocks nested sandbox-exec")
        self.assertEqual(report["status"], status, (report, logs))
        self.assertEqual(result.returncode, {"passed": 0, "failed": 1, "blocked": 2}[status])
        self.assertEqual(report, json.loads((out / "report.json").read_bytes()))
        self.assertEqual(report["map_sha256"], sha256(config.read_bytes()).hexdigest())
        for path, digest in report["artifacts"].items():
            self.assertEqual(sha256((out / path).read_bytes()).hexdigest(), digest)
        for check in report["checks"]:
            if check["kind"] == "server":
                port = urlsplit(check["origin"]).port
                with socket.socket() as probe:
                    self.assertNotEqual(probe.connect_ex(("127.0.0.1", port)), 0, "server still running")
        return report

    def require_loopback(self):
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", 0))
            except PermissionError:
                self.skipTest("The host forbids local servers")

    def test_snapshot_copy_and_fresh_output(self):
        changed = self.repo / "examples/project-qa/notes.py"
        changed.write_text("modified after commit")
        deps = self.repo / "node_modules"
        deps.mkdir()
        dep = deps / "dep.txt"
        dep.write_text("original")
        plan = {"node_modules": True, "commands": [
            ["{python}", "-c", """
import os
from pathlib import Path
assert 'PROJECT_QA_SECRET' not in os.environ
assert 'HTTPServer' in Path('examples/project-qa/notes.py').read_text()
Path('node_modules/dep.txt').write_text('changed')
Path('build').write_text('worked')
"""], ["{python}", "-c", "print(open('build').read())"]]}
        report = self.invoke(plan, "passed", "run", "--commit", self.commit)
        self.assertEqual(report["commit"], self.commit)
        self.assertEqual((self.root / "run/command-1.log").read_text(), "worked\n")
        self.assertFalse((self.repo / "build").exists())
        self.assertEqual(dep.read_text(), "original")
        self.assertEqual(changed.read_text(), "modified after commit")
        result = subprocess.run([sys.executable, "-IB", QA, "--repo", self.repo,
                                 "--map", self.root / "run.json", "--out", self.root / "run"],
                                capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(report, json.loads((self.root / "run/report.json").read_bytes()))

    def test_invalid_plans_and_inputs_never_execute(self):
        base = {"commands": [["{python}", "-c", "raise SystemExit(9)"]]}
        server = {"argv": ["echo"], "ready": "/"}
        for i, invalid in enumerate([
            {"cwd": "../"}, {"commands": ["shell command"]}, {"unknown": "field"},
            {"server": server, "http": [{"path": "//other.invalid/"}]},
            {"server": server, "http": [{"path": "/", "method": "POST", "samples": 2}]},
            {"server": server, "browser": {"path": "/", "steps": [{"op": "click", "selector": "#x"}]}},
            {"node_modules": True},
        ]):
            self.assertEqual(self.invoke(base | invalid, "blocked", f"bad-{i}")["checks"], [])
        self.assertEqual(self.invoke(base, "blocked", "pin", "--commit", "HEAD")["checks"], [])
        (self.repo / "node_modules").mkdir()
        (self.repo / "node_modules/escape").symlink_to(self.repo)
        self.assertEqual(self.invoke(base | {"node_modules": True}, "blocked", "links")["checks"], [])

    def test_nonzero_and_timeout_stop_later_commands(self):
        for i, source in enumerate(["raise SystemExit(7)", "import time; time.sleep(10)"]):
            report = self.invoke({"commands": [["{python}", "-c", source], ["never-run"]],
                                  "timeout_s": 1}, "failed", f"failure-{i}")
            self.assertEqual(len(report["checks"]), 1)
            self.assertEqual(report["checks"][0]["status"], "failed")
            self.assertEqual(report["checks"][0].get("exit"), 7 if i == 0 else None)

    def test_server_not_ready_or_exited(self):
        self.require_loopback()
        self.plan["timeout_s"] = 1
        self.plan["server"]["ready"] = "/missing"
        slow = self.invoke(self.plan, "failed", "timeout")
        self.assertEqual(slow["checks"][-1]["kind"], "server")
        self.plan["server"]["argv"] = ["{python}", "-c", "raise SystemExit(5)"]
        early = self.invoke(self.plan, "failed", "early")
        self.assertEqual(early["checks"][-1]["kind"], "server")

    def test_http_budget_wrong_body_and_database(self):
        self.require_loopback()
        del self.plan["browser"]
        self.plan["sqlite"]["rows"] = [["api"]]
        report = self.invoke(self.plan, "passed")
        self.assertEqual(report["checks"][-1]["rows"], [["api"]])
        self.assertEqual(len(report["checks"][-2]["samples_ms"]), 20)
        self.plan["sqlite"]["rows"] = []
        self.assertEqual(self.invoke(self.plan, "failed", "db")["checks"][-1]["kind"], "sqlite")
        self.plan["http"][-1]["p95_ms"] = 0
        budget = self.invoke(self.plan, "failed", "slow")["checks"][-1]
        self.assertGreater(budget["p95_ms"], 0)
        self.plan["http"][-1]["contains"] = "wrong"
        wrong = self.invoke(self.plan, "failed", "body")["checks"][-1]
        self.assertNotIn("p95_ms", wrong)
        self.assertEqual(wrong["status_code"], 200)

    @unittest.skipUnless(os.environ.get("PROJECT_QA_BROWSER") == "1", "Requires local Chromium and Playwright")
    def test_first_redirect_stops_even_same_origin_chain(self):
        self.require_loopback()
        (self.repo / "redirect.py").write_text("""
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
class Redirect(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/ready":
            self.send_response(200)
        else:
            self.send_response(302)
            self.send_header("Location", "/second" if self.path == "/first" else "http://127.0.0.1:1/end")
        self.end_headers()
HTTPServer(("127.0.0.1", int(os.environ["PORT"])), Redirect).serve_forever()
""")
        self.git("add", "redirect.py")
        self.git("-c", "user.name=QA", "-c", "user.email=qa@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "redirect fixture")
        plan = {"server": {"argv": ["{python}", "redirect.py"], "ready": "/ready"},
                "browser": {"path": "/first", "steps": [{"op": "text", "selector": "body", "value": ""}]}}
        result = self.invoke(plan, "failed")
        self.assertEqual(result["checks"][-1]["blocked"], ["redirect"])
        log = (self.root / "run/server.log").read_text()
        self.assertIn("GET /first ", log)
        self.assertNotIn("GET /second ", log)

    @unittest.skipUnless(os.environ.get("PROJECT_QA_BROWSER") == "1", "Requires local Chromium and Playwright")
    def test_real_browser_and_failure_media(self):
        self.require_loopback()
        success = self.invoke(self.plan, "passed")
        self.assertEqual(success["checks"][-2]["steps"][-1]["text"], "api, browser")
        self.assertEqual(success["checks"][-1]["rows"], [["api"], ["browser"]])
        self.plan["browser"]["steps"][-1]["value"] = "missing"
        result = self.invoke(self.plan, "failed", "wrong")
        self.assertEqual(result["checks"][-1]["kind"], "browser")
        for report in success, result:
            self.assertIn("screenshot.png", report["artifacts"])
            self.assertIn("video.webm", report["artifacts"])


if __name__ == "__main__":
    unittest.main()
