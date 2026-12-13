"""Check the actual contents of an unpacked release without local runtimes."""
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]


class DoctorTest(unittest.TestCase):
    def test_archive_and_untracked_changes(self):
        with TemporaryDirectory() as work:
            tool = Path(work) / "tools/doctor.py"
            tool.parent.mkdir()
            shutil.copyfile(ROOT / "tools/doctor.py", tool)
            package = Path(work) / "vendor/pstack"
            shutil.copytree(ROOT / "vendor/pstack", package, ignore=shutil.ignore_patterns("node_modules"))

            def check(expected):
                result = subprocess.run([sys.executable, "-I", str(tool), "--source-only"],
                                        env={"PATH": ""}, cwd=work, capture_output=True, timeout=15)
                self.assertEqual(result.returncode, expected, result.stderr)

            (package / ".DS_Store").touch()
            (package / "node_modules").mkdir()
            check(0)
            unexpected = package / "unused.md"
            unexpected.touch()
            check(1)
            unexpected.unlink()
            watcher = package / "skills/poteto-mode/scripts/watch-pr/watch-pr"
            watcher.chmod(0o644)
            check(1)
            watcher.chmod(0o755)
            (package / "plugin.json").write_bytes(b"{}")
            check(1)


if __name__ == "__main__":
    unittest.main()
