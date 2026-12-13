"""HTTP discovery and browser regression. Real browser tests are opt-in."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_engineering_lab import EXAMPLES, command, fixture
import lab_bootstrap as boot


class BootstrapTests(unittest.TestCase):
    def test_unique_server_and_dependencies(self):
        files = dict()
        for lang in ("python", "node"):
            server = next((EXAMPLES / lang).glob("server.*"))
            files[server.name] = server.read_text()
            app = boot.discover({server.name: files[server.name], "cli.py": "import os"})
            self.assertEqual(app["driver"], lang)
        with self.assertRaisesRegex(ValueError, "exactly one"):
            boot.discover(files)
        with TemporaryDirectory() as t:
            python = {"ui.py": files["server.py"]}
            with self.assertRaisesRegex(ValueError, "calc"):
                boot.prepare(Path(t), python, boot.discover(python), [])

    def test_existing_text_cannot_pass(self):
        start = dict(path="/", visible_text="Ready")
        button = dict(path="/", button=dict(text="Go"), visible_text="Ready! Done")
        browser = dict(visits=[start, button])
        self.assertFalse(boot.observation(browser, "Ready"))
        self.assertTrue(boot.observation(browser, "Done"))
        self.assertFalse(boot.observation(dict(visits=[start]), ""))

    @unittest.skipUnless(os.getenv("LAB_BROWSER") == "1" and sys.platform == "darwin",
                         "Set LAB_BROWSER=1 on macOS with local Playwright and Chromium")
    def test_cli_patch_browser_regression(self):
        for lang in ("python", "node"):
            with self.subTest(lang=lang), TemporaryDirectory() as directory:
                tmp = Path(directory).resolve()
                repo = fixture(tmp, lang)
                res = command(repo, lang, "--scripted", EXAMPLES / (lang+"-actions.json"), "--out", tmp/"lab")
                self.assertEqual(res["status"], "ready_for_review")
                args = ["--repo", repo, "--lab", tmp/"lab", "--input", EXAMPLES/(lang+".json"),
                        "--out", tmp/"browser", "--expect", "Sum 15"]
                with redirect_stdout(io.StringIO()) as stdout:
                    code = boot.main(list(map(str, args)))
                self.assertEqual(code, 0, stdout.getvalue())
                report = json.loads(stdout.getvalue())
                self.assertEqual(report["transition"], "red_to_green")
                self.assertEqual(report["patch_sha256"], res["patch_sha256"])
                self.assertEqual(report["after"]["matches"], [{"path": "/", "button": "Compute"}])
                for state in ("before", "after"):
                    for name in ("screenshot.png", "video.webm"):
                        self.assertGreater((tmp / "browser" / state / name).stat().st_size, 100)


if __name__ == "__main__":
    unittest.main()
