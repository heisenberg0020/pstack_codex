"""One real desktop trial through the same CLI used to check the final tree."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_app_trial as fixture
from test_app_trial_continuity import PAGE, STEPS


class FinalDesktop(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("PSTACK_ELECTRON") and os.environ.get("DESKTOP_QA") == "1",
                         "Requires an Electron runtime")
    def test_changed_route_queue_and_landed_tree(self):
        case = fixture.TrialTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        page = case.repo / "index.html"
        page.write_text(PAGE.replace('<button id="catalog"', '<button hidden id="catalog"'))
        case.git("commit", "-qam", "initial reader")
        base = case.git("rev-parse", "HEAD")
        page.write_text(PAGE.replace('<button id="story"', '<button hidden id="story"')
                        .replace("private-fixture-B", "private-fixture-A"))
        case.git("commit", "-qam", "new path")
        goal = dict(id="queue", entry=["Interview"], action=["readStory"], state=["progress"],
                    mode="extend", preserve=["story", "session", "playing", "paused"])
        case.args.map.write_text(json.dumps(dict(product=dict(goals=[goal]),
                                                  desktop=dict(entry="main.cjs", steps=STEPS))))
        args = ["--repo", case.repo, "--base", base, "--map", case.args.map, "--fixture", case.args.fixture,
                "--out", case.home / "results"]
        def invoke(action, *flags):
            tool = Path(__file__).resolve().parents[1] / "tools/acceptance.py"
            proc = subprocess.run([sys.executable, "-IB", tool, action, *args, *flags],
                                  text=True, capture_output=True, timeout=120)
            self.assertTrue(proc.stdout, proc.stderr)
            return json.loads(proc.stdout)
        report = invoke("run")
        self.assertEqual("passed", report["status"], report)
        self.assertEqual("fixed", report["checks"]["queue"])
        self.assertEqual("preserved", report["checks"]["paused"])
        self.assertFalse(report["approved"])
        self.assertTrue(invoke("status", "--merged", "HEAD")["merged_tree_matches"])
        self.assertEqual("stale", invoke("status", "--merged", base)["status"])


if __name__ == "__main__":
    unittest.main()
