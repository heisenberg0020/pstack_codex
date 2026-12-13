"""End-to-end acceptance in a local throwaway checkout and local release channel."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "tools/sandcastle.py"
SERVER = """
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
class Server(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(500 if broken and self.path == '/missing' else 200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.end_headers()
        text = 'ok'
        if self.path == '/':
            text = '''<a href="/detail">Detail</a>
<a href="http://other.invalid/">External</a>
<a href="/ignore?logout=true">Skip</a>
<a href="/delete">Unsafe</a><button onclick="throw Error('bad')">删除</button>
<button onclick="document.body.innerText='BUTTON'">Test</button>'''
            if not broken:
                text = text.replace('BUTTON', 'OK')
        if self.path == '/detail':
            text = '<a href="/missing">More</a><a href="/">Cycle</a>'
            if broken:
                text += '<p role="alert">Danger</p><script>throw Error("Client problem")</script>'
        self.wfile.write(text.encode())
HTTPServer(('127.0.0.1', int(os.environ['PORT'])), Server).serve_forever()
"""


class LocalDelivery(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / "app"
        self.repo.mkdir()
        self.git("init", "-q")
        self.plan = self.root / "map.json"
        self.plan.write_text(json.dumps({"commands": [["{python}", "app.py"]]}))
        self.review = self.root / "review.json"
        self.site = self.root / "site"
        self.version = "v1.0.0"

    def git(self, *args):
        return subprocess.check_output(["git", "-c", "user.name=QA", "-c", "user.email=qa@example.invalid",
                                        "-c", "commit.gpgsign=false", *args], cwd=self.repo, text=True).strip()

    def revision(self, source):
        (self.repo / "app.py").write_text(source)
        self.git("add", "app.py")
        self.git("commit", "-qm", "fixture")
        self.commit = self.git("rev-parse", "HEAD")
        self.review_state()

    def review_state(self, *objections):
        self.review.write_text(json.dumps(dict(commit=self.commit, version=self.version, objections=objections)))

    def call(self, status, *argv):
        result = subprocess.run([sys.executable, "-IB", CLI, *argv], capture_output=True, timeout=40)
        data = json.loads(result.stdout)
        for log in self.root.glob("*/qa/*.log"):
            if "sandbox_apply: Operation not permitted" in log.read_text(errors="replace"):
                self.skipTest("Host blocks nested sandbox-exec")
        self.assertEqual(data["status"], status, (data, result.stderr))
        self.assertEqual(result.returncode, {"paused": 2, "blocked": 2, "regression": 1,
                                            "rolled_back": 1}.get(status, 0))
        return data

    def prepare(self, name, status="ready_for_review", *args):
        self.out = self.root / name
        data = self.call(status, "prepare", "--repo", self.repo, "--commit", self.commit,
                         "--version", self.version, "--map", self.plan, "--review", self.review,
                         "--out", self.out, *args)
        if status == "ready_for_review":
            self.options = ["--out", self.out, "--confirm", data["digest"], "--site", self.site]
        return data

    def stage(self, *args):
        data = self.call("staged", "stage", *self.options, *args)
        self.pin = ["--release-sha256", data["release_sha256"]]
        return data

    def promote(self, status="promoted"):
        return self.call(status, "promote", *self.options, *self.pin)

    def active(self):
        return json.loads((self.site / "current.json").read_bytes())

    def test_local_promotion_recovery(self):
        self.revision("print('version one')")
        self.prepare("one")
        one = self.stage()
        self.review_state("wait")
        self.promote("paused")
        self.assertIsNone(self.active())
        self.review_state()
        self.promote()
        current = self.active()
        self.assertEqual(current["release_sha256"], one["release_sha256"])
        report = json.loads((self.site / self.version / "health/report.json").read_bytes())
        self.assertEqual(report["artifact_sha256"], one["source_sha256"])
        self.version = "v2.0.0"
        self.revision("print('version two')")
        self.prepare("two")
        failing = self.root / "fail.json"
        detect = f"print(open({str(self.site / 'current.json')!r}).read()); raise SystemExit(1)"
        failing.write_text(json.dumps({"commands": [["{python}", "-c", detect]]}))
        self.stage("--health", failing)
        self.promote("rolled_back")
        self.assertEqual(self.active(), current)
        log = self.site / self.version / "health/command-0.log"
        self.assertIn(self.version, log.read_text())
        self.promote("blocked")
        self.version = "v2.0.1"
        self.revision("print('hotfix')")
        self.prepare("hotfix")
        self.stage()
        archive = self.site / self.version / "source.tar"
        intact = archive.read_bytes()
        archive.write_bytes(b"tampered")
        self.promote("blocked")
        self.assertEqual(self.active(), current)
        archive.write_bytes(intact)
        self.promote()
        self.assertEqual(self.active()["version"], self.version)
        self.call("restored", "rollback", "--site", self.site, *self.pin)
        self.assertEqual(self.active(), current)
        self.call("blocked", "rollback", "--site", self.site, *self.pin)
        self.assertEqual(self.git("tag"), "")
        self.assertEqual(self.git("status", "--porcelain"), "")

    @unittest.skipUnless(os.environ.get("PROJECT_QA_BROWSER") == "1", "Enable Playwright integration")
    def test_explore_report_then_reverify(self):
        self.plan.write_text(json.dumps({"server": {"argv": ["{python}", "app.py"], "ready": "/"},
                                         "browser": {"path": "/", "explore": {
                                             "limit": 6, "depth": 2, "buttons": True,
                                             "error_text": "BUTTON", "capture_text": True}}}))
        self.revision("broken=True\n" + SERVER)
        failed = self.prepare("original", "regression")
        proof = self.out
        report = json.loads((proof / "regression.json").read_bytes())
        self.assertTrue((proof / failed["inbox"]).is_file())
        self.assertEqual(len(report["findings"]), 3, report)
        errors = str(report["findings"])
        for label in ("HTTP 500", "JS: Client problem", "Visible alert: Danger", "Visible error: BUTTON"):
            self.assertIn(label, errors)
        checks = json.loads((proof / "qa/report.json").read_bytes())
        for entry in report["findings"]:
            image = (proof / "qa" / entry["screenshot"]).read_bytes()
            self.assertTrue(image.startswith(b"\x89PNG"))
            self.assertEqual(sha256(image).hexdigest(), checks["artifacts"][entry["screenshot"]])
        retry = ["--retry-from", proof, "--regression-sha256", failed["regression_sha256"]]
        self.prepare("stale", "blocked", *retry)
        self.revision("broken=False\n" + SERVER.replace('href="/missing"', 'href="/"'))
        hidden = self.prepare("hidden", "blocked", *retry)
        self.assertIn("was not exercised", hidden["error"])
        self.revision("broken=False\n" + SERVER)
        self.prepare("bad-sha", "blocked", *retry[:-1], "0" * 64)
        candidate = self.prepare("fixed", "ready_for_review", *retry)
        self.assertEqual(candidate["resolved_regression_sha256"], failed["regression_sha256"])
        browser = json.loads((self.out / "qa/browser.json").read_bytes())
        self.assertEqual([v["path"] for v in browser["visits"]], ["/", "/detail", "/", "/missing"])
        self.assertEqual(browser["visits"][2]["visible_text"], "OK")
        self.assertEqual(browser["skipped_sensitive"], 2)
        self.assertFalse(browser["blocked"] or browser["findings"])
        self.stage()
        self.promote()
        results = json.loads((self.site / self.version / "health/report.json").read_bytes())
        self.assertEqual(results["artifact_sha256"], candidate["source_sha256"])


if __name__ == "__main__":
    unittest.main()
