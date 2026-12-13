"""Exercise the sandbox boundary with disposable, synthetic Python projects."""
import os
from pathlib import Path
from runpy import run_path
import socket
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


run_python = run_path(Path(__file__).resolve().parents[1] / "tools/benny_sandbox.py")["run_python"]


class SandboxTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.parent = Path(tmp.name).resolve()
        self.root = self.parent / "app"
        self.root.mkdir()
        self.cli = self.root / "app.py"
        self.cli.write_text("print('OK')")

    def require_sandbox(self):
        try:
            result = run_python(self.root, ["app.py"], "")
        except RuntimeError as exc:
            reason = str(exc)
            if ("sandbox_apply: Operation not permitted" in reason or
                    "requires bubblewrap" in reason or
                    "bwrap: Creating new namespace failed" in reason or
                    "bwrap: No permissions to create new namespace" in reason):
                self.skipTest(reason)
            raise
        self.assertEqual(result, {"exit": 0, "stdout": "OK\n", "stderr": ""})

    def test_never_falls_back_to_an_unsandboxed_process(self):
        self.cli.write_text("from pathlib import Path; Path('leak').touch()")
        with patch("sys.platform", "unsupported"), self.assertRaises(RuntimeError):
            run_python(self.root, ["app.py"], "")
        self.assertFalse((self.root / "leak").exists())
        for argv in (["-c", "print(1)"], ["-m", "http.server"], ["../other.py"]):
            with self.assertRaises(RuntimeError):
                run_python(self.root, argv, "")

    def test_isolation_and_exit_status(self):
        self.require_sandbox()
        outside = self.parent / "private.txt"
        outside.write_text("fake secret")
        (self.root / "link").symlink_to(outside)
        self.cli.write_text("""
import os, socket, sys, tempfile
from pathlib import Path

assert "BENNY_TEST_TOKEN" not in os.environ
for path in (Path(sys.argv[1]), Path("link")):
    for mode in ("r", "a"):
        try:
            path.open(mode).close()
        except OSError:
            pass
        else:
            raise AssertionError("host file was accessible")
try:
    Path("app.py").open("a").close()
except OSError:
    pass
else:
    raise AssertionError("source was writable")
try:
    socket.create_connection(("127.0.0.1", int(sys.argv[2])), timeout=0.5)
except OSError as exc:
    # Permission denied on macOS. Linux has a private, unconnected network.
    if sys.platform == "darwin":
        assert isinstance(exc, PermissionError), exc
else:
    raise AssertionError("network was accessible")
with tempfile.TemporaryDirectory() as tmp:
    Path(tmp, "local").write_text("OK")
print(sys.stdin.read(), end="")
sys.exit("expected error")
""")
        with socket.socket() as listener, patch.dict(os.environ, BENNY_TEST_TOKEN="secret"):
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            args = ["app.py", str(outside), str(listener.getsockname()[1])]
            result = run_python(self.root, args, "中文\n")
        self.assertEqual(result, {"exit": 1, "stdout": "中文\n", "stderr": "expected error\n"})
        self.assertEqual(outside.read_text(), "fake secret")

    def test_subprocess_unit_suite(self):
        self.require_sandbox()
        (self.root / "test_app.py").write_text("""
import subprocess, sys, unittest
class TestApp(unittest.TestCase):
    def test_cli(self):
        self.assertEqual(subprocess.check_output([sys.executable, "app.py"]), b"OK\\n")
""")
        result = run_python(self.root, ["-m", "unittest", "discover"], "")
        self.assertEqual(result["exit"], 0, result)
        self.assertIn("Ran 1 test", result["stderr"])

    def test_limits(self):
        self.require_sandbox()
        self.cli.write_text("print('A' * (1 << 20))")
        with self.assertRaisesRegex(RuntimeError, "output"):
            run_python(self.root, ["app.py"], "")
        self.cli.write_text("import time; time.sleep(15)")
        with self.assertRaisesRegex(RuntimeError, "timed out"):
            run_python(self.root, ["app.py"], "", timeout=1)


if __name__ == "__main__":
    unittest.main()
