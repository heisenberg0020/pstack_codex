"""An operator can start from a label without naming the code or learned decisions."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import product_review


class Discovery(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.repo = self.home / "repo"
        self.repo.mkdir()
        self.git("init", "--template=", "-b", "main")
        (self.repo / "menu.ts").write_text("menu.add('写日记', openJournal)\n")
        (self.repo / "reader.ts").write_text(
            "export function openJournal() {\n loadProgress();\n openArchive();\n}\n")
        (self.repo / "README.md").write_text("单击写日记即可保存。\n")
        (self.repo / "test").mkdir()
        (self.repo / "test/orphan.ts").write_text("button('写日记', openAdmin)\n")
        (self.repo / "old.ts").write_text("// 写日记\nfunction openRetired(){ loadStories() }\n")
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")
        self.base = self.git("rev-parse", "HEAD")

    def git(self, *args):
        return subprocess.check_output(["git", "-c", "core.hooksPath=/dev/null",
                                        "-c", "user.name=Test", "-c", "commit.gpgsign=false",
                                        "-c", "user.email=test@example.test", *args],
                                       cwd=self.repo).decode().strip()

    def test_anchor_to_handler_to_other_user_paths(self):
        (self.repo / "menu.ts").write_text("dirty")
        found = product_review.discover(self.repo, self.base, "写日记")
        self.assertEqual("advisory", found["status"])
        self.assertEqual({"menu.ts", "README.md"}, {h["path"] for h in found["locations"]})
        self.assertIn("openArchive", {item["name"] for item in found["actions"]})
        self.assertIn("loadProgress", {item["name"] for item in found["state"]})
        self.assertIn("reader.ts:2", found["report"])
        self.assertNotIn("openAdmin", json.dumps(found))
        self.assertNotIn("openRetired", json.dumps(found))

    def test_unknown_label_no_false_absence_claim(self):
        cmd = [sys.executable, "-IB", product_review.__file__, "discover", "--repo", self.repo,
               "--base", self.base, "--query", "其他"]
        result = json.loads(subprocess.check_output(cmd, text=True))
        self.assertEqual("advisory", result["status"])
        self.assertFalse(result["locations"])
        self.assertIn("未定位", result["report"])

    def test_discovered_actions_can_be_verified_across_modules(self):
        goal = dict(id="new_page", entry=["写日记"], action=["openJournal"], state=["loadProgress"])
        proposal = dict(goals=[goal])
        result = product_review.review(self.repo, self.base, proposal)
        self.assertIn("overlap", {f["kind"] for f in result["findings"]})
        self.assertIn("openArchive", result["report"])
        self.assertIn("loadProgress", result["report"])

    def test_unrelated_words_do_not_imply_shared_state(self):
        goal = dict(id="reader", entry=["写日记"], action=["openJournal"], state=["loadStories"])
        result = product_review.review(self.repo, self.base, dict(goals=[goal]))
        self.assertNotIn("overlap", {f["kind"] for f in result["findings"]})


if __name__ == "__main__":
    unittest.main()
