"""Offline, disposable Git fixtures with actual Python and Node services."""
from base64 import b64encode
from hashlib import sha256, sha512
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest
import zipfile

CLI = Path(__file__).resolve().parents[1] / "tools/lab_stack.py"

API = """
from http.server import HTTPServer, BaseHTTPRequestHandler
import json, os, sqlite3
assert "CANARY" not in os.environ
class API(BaseHTTPRequestHandler):
    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["content-length"])))
        assert data == dict(username=os.environ["QA_USER"], password=os.environ["QA_PASSWORD"])
        self.send_response(200)
        scope = {"/restricted": "Path=/login-only", "/expired": "Max-Age=0"}.get(self.path, "Path=/")
        self.send_header("Set-Cookie", "sid=only-this-session; HttpOnly; " + scope)
        if self.path == "/multi":
            self.send_header("Set-Cookie", "role=test; Path=/")
            self.send_header("Set-Cookie", "irrelevant=skip; Path=/other")
            self.send_header("Set-Cookie", "gone=skip; Max-Age=0")
        self.end_headers()

    def do_GET(self):
        expected = {"sid=only-this-session"}
        if self.path == "/multi-check":
            expected.add("role=test")
        if self.path not in ("/private", "/multi-check"):
            status, text = 200, str(units(6))
        elif set(self.headers.get("Cookie", "").split("; ")) != expected:
            status, text = 401, "denied"
        else:
            with sqlite3.connect(os.environ["QA_DB"]) as db:
                db.execute("UPDATE cart SET items=items+1")
            status, text = 200, "signed in"
        self.send_response(status)
        self.end_headers()
        self.wfile.write(text.encode())
HTTPServer((os.environ["HOST"],int(os.environ["PORT"])), API).serve_forever()
"""
WEB = """
const http = require("node:http");
http.createServer((req,res) => {
  http.get(process.env.API_URL + '/', response => {
    response.on('data', chunk => res.end('total=' + (Number(chunk)+extra)));
  });
}).listen(+process.env.PORT, process.env.HOST);
"""


def wheel(folder, name, code, depends=""):
    file = folder / f"{name}-1.0-py3-none-any.whl"
    with zipfile.ZipFile(file, "w") as z:
        meta = name + "-1.0.dist-info/"
        z.writestr(name + ".py", code)
        z.writestr(meta + "WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        z.writestr(meta + "METADATA", f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n{depends}\n")
        z.writestr(meta + "RECORD", "")
    return name + "==1.0 --hash=sha256:" + sha256(file.read_bytes()).hexdigest() + "\n"


def npm(repo):
    contents = {"package.json": '{"name":"extra","version":"1.0.0"}', "index.js": "module.exports=2"}
    file = repo / "extra.tgz"
    with tarfile.open(file, "w:gz") as f:
        for path, value in contents.items():
            info = tarfile.TarInfo("package/" + path)
            info.size = len(value)
            f.addfile(info, BytesIO(value.encode()))
    package = dict(name="stack", version="1.0.0", dependencies=dict(extra="file:extra.tgz"),
                   scripts=dict(postinstall="exit 99"))
    extra = dict(version="1.0.0", resolved="file:extra.tgz",
                 integrity="sha512-" + b64encode(sha512(file.read_bytes()).digest()).decode())
    (repo / "package.json").write_text(json.dumps(package))
    (repo / "package-lock.json").write_text(json.dumps(dict(
        lockfileVersion=3, packages={"": package, "node_modules/extra": extra})))


class StackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.repo = self.tmp / "app"
        self.repo.mkdir()
        self.git("init", "-q")
        self.plan = self.tmp / "selected.json"
        self.wheels = self.tmp / "wheels"
        self.wheels.mkdir()
        self.counter = 0

    def git(self, *args):
        subprocess.run(["git", "-C", self.repo, "-c", "user.name=test", "-c", "user.email=a@b.invalid",
                        "-c", "commit.gpgsign=false", *args], check=True,
                       env=dict(PATH=os.environ["PATH"], HOME=str(self.tmp), GIT_CONFIG_NOSYSTEM="1"))

    def invoke(self, plan=None, expected="passed", extra=()):
        self.counter += 1
        out = self.tmp / str(self.counter)
        cmd = [sys.executable, "-IB", CLI, "--repo", self.repo, "--out", out]
        if plan:
            self.plan.write_text(json.dumps(plan))
            cmd.extend(["--map", self.plan, "--wheels", self.wheels])
        p = subprocess.run([*cmd, *extra], capture_output=True, text=True, timeout=60,
                           env=dict(os.environ, CANARY="never-transfer-this-value"))
        if "sandbox_apply: Operation not permitted" in p.stdout:
            self.skipTest("Host cannot start the macOS sandbox")
        self.assertTrue(p.stdout, p.stderr)
        report = json.loads(p.stdout)
        self.assertEqual(report["status"], expected, report)
        self.assertEqual(report, json.loads((out / "report.json").read_text()))
        self.assertNotIn("only-this-session", p.stdout)
        self.assertNotIn("never-transfer-this-value", p.stdout)
        for row in report["started"]:
            with self.assertRaises(OSError):
                socket.create_connection(("127.0.0.1", row["port"]), timeout=1).close()
        return json.loads((out / "plan.json").read_text()) if plan is None else report

    def setup_stack(self, install=False):
        if install:
            npm(self.repo)
            lock = wheel(self.wheels, "calc", "from unit import price\ndef units(n):return price*n",
                         "Requires-Dist: unit==1.0")
            lock += wheel(self.wheels, "unit", "price=7")
            (self.repo / "requirements.lock").write_text(lock)
        py = "from calc import units" if install else "units=lambda n:7*n"
        js = "const extra = require('extra');" if install else "const extra = 2;"
        (self.repo / "api.py").write_text(py + "\n" + API)
        (self.repo / "web.cjs").write_text(js + "\n" + WEB)
        (self.repo / "seed.sql").write_text("CREATE TABLE cart(items INT);INSERT INTO cart VALUES (6);")
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")
        plan = self.invoke(expected="inspected")
        self.assertEqual(plan["services"]["web"]["depends_on"], ["api"])
        plan.update(timeout_s=12, login=dict(service="api", path="/login", protected="/private",
                                            contains="signed in"),
                    sqlite=dict(seed="seed.sql", query="SELECT items FROM cart", rows=[[7]]),
                    http=[dict(service="web", path="/", contains="total=44")])
        return plan

    def test_inspect_and_invalid_plans_do_not_start_apps(self):
        plan = self.setup_stack()
        self.assertIn("commit", self.invoke(dict(plan, commit="0"*40), "blocked")["error"])
        plan["services"]["api"]["depends_on"] = ["web"]
        self.assertEqual(self.invoke(plan, "blocked")["started"], [])
        plan["services"]["api"]["entry"] = "../api.py"
        self.assertIn("entry", self.invoke(plan, "blocked")["error"])

    @unittest.skipUnless(sys.platform == "darwin", "Requires the macOS service sandbox")
    def test_real_lab_replay_before_service_checks(self):
        fixtures = CLI.parents[1] / "examples/lab"
        shutil.copytree(fixtures / "python", self.repo, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__"))
        self.git("add", ".")
        self.git("commit", "-qm", "lab")
        plan = self.invoke(expected="inspected")
        self.invoke(plan, "ready_only")
        plan["http"] = [dict(service="server", path="/", contains="Sum 15")]
        self.invoke(plan, "failed")
        lab = self.tmp / "proposal"
        spec = fixtures / "python.json"
        p = subprocess.run([sys.executable, "-IB", CLI.with_name("engineering_lab.py"),
                            "--repo", self.repo, "--out", lab, "--input", spec, "--scripted",
                            fixtures / "python-actions.json"], capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        args = ["--lab", lab, "--input", spec]
        self.assertEqual(self.invoke(plan, extra=args)["patch_sha256"], json.loads(p.stdout)["patch_sha256"])
        (lab / "candidate.patch").write_text("changed")
        self.assertEqual(self.invoke(plan, "blocked", args)["started"], [])

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("npm"), "Requires macOS and npm")
    def test_offline_dependencies_database_and_cross_service_login(self):
        plan = self.setup_stack(install=True)
        report = self.invoke(plan)
        self.assertEqual(set(report["dependencies"]), {"requirements.lock", "package-lock.json"})
        self.assertEqual([row["name"] for row in report["started"]], ["api", "web"])
        self.assertEqual(report["session"], [401, 200, 200, 401])
        self.assertEqual(report["sqlite"], "passed")
        self.assertFalse((self.repo / "node_modules").exists())
        (self.wheels / "unit-1.0-py3-none-any.whl").write_bytes(b"changed package")
        failure = self.invoke(plan, "blocked")
        self.assertEqual(failure["started"], [])
        self.assertIn("requirements.lock", failure["error"])

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("node"), "Requires macOS and Node")
    def test_cookie_path_expiry_and_multiple_headers(self):
        plan = self.setup_stack()
        for path in ("/restricted", "/expired"):
            with self.subTest(path=path):
                plan["login"]["path"] = path
                self.assertEqual(self.invoke(plan, "failed")["step"], "check login")
        plan["login"].update(path="/multi", protected="/multi-check")
        self.assertEqual(self.invoke(plan)["session"], [401, 200, 200, 401])

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("node"), "Requires macOS and Node")
    def test_failure_stops_the_stack_and_each_run_gets_a_fresh_database(self):
        plan = self.setup_stack()
        plan["login"]["contains"] = "wrong account"
        self.assertEqual(self.invoke(plan, "failed")["step"], "check login")
        plan["login"]["contains"] = "signed in"
        plan["sqlite"]["rows"] = [[6]]
        self.assertEqual(self.invoke(plan, "failed")["step"], "check SQLite")
        plan["sqlite"]["rows"] = [[7]]
        self.invoke(plan)


if __name__ == "__main__":
    unittest.main()
