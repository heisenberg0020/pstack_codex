"""Product decisions on committed code, without account or network access."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))


class ProductReview(unittest.TestCase):
    def setUp(self):
        import product_review
        self.product = product_review
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.repo = self.home / "app"
        self.repo.mkdir()
        self.memory = self.home / "private.db"
        self.git("init", "--template=", "-b", "main")
        (self.repo / "reader.ts").write_text(
            "// openStory draft\nmenu.add('故事时间线', openStory)\n"
            "function openStory() { read(storyProgress) }\n")
        (self.repo / "README.md").write_text("从故事时间线打开访谈，可以书写笔记。\n")
        (self.repo / "test").mkdir()
        (self.repo / "test/fake.ts").write_text("fake('skyMap', showGalaxy, nightMode)\n")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD")
        self.goal = dict(id="read", entry=["故事时间线", "chronology"],
                         action=["openStory"], state=["storyProgress"])
        self.spec = dict(goals=[self.goal])

    def git(self, *args):
        return subprocess.check_output(["git", "-c", "core.hooksPath=/dev/null",
                                        "-c", "user.name=Test", "-c", "commit.gpgsign=false",
                                        "-c", "user.email=test@example.test", *args],
                                       cwd=self.repo).decode().strip()

    def review(self):
        return self.product.review(self.repo, self.base, self.spec, self.memory)

    @staticmethod
    def kinds(result):
        return {f["kind"] for f in result["findings"]}

    def test_follow_entry_to_existing_behavior_and_data_at_base(self):
        (self.repo / "reader.ts").write_text("uncommitted\n")
        result = self.review()
        self.assertEqual("review_required", result["status"])
        self.assertIn("overlap", self.kinds(result))
        locations = {(r["path"], r["line"]) for r in result["evidence"]}
        self.assertTrue({("reader.ts", 2), ("reader.ts", 3), ("README.md", 1)} <= locations)
        self.assertIn("reader.ts:2", result["report"])
        self.assertIn("复用", result["report"])

    def test_approved_extension_keeps_existing_user_paths(self):
        self.goal.update(mode="extend", preserve=["save_notes", "open_interview"])
        result = self.review()
        self.assertEqual("passed", result["status"])
        self.assertEqual({"save_notes", "open_interview", "read"}, set(result["requirements"]))
        self.goal["preserve"] = []
        self.assertIn("compatibility", self.kinds(self.review()))

    def test_no_duplicate_from_one_word_tests_or_substrings(self):
        self.goal.update(action=["showGalaxy"], state=["nightMode"])
        self.assertNotIn("overlap", self.kinds(self.review()))
        self.goal.update(entry=["skyMap"])
        result = self.review()
        self.assertNotIn("overlap", self.kinds(result))
        self.assertFalse(result["evidence"])
        self.goal.update(entry=["story"], action=["openStor"], state=["progress"])
        self.assertFalse(self.review()["evidence"])

    def test_scope_growth_requests_small_trial_before_bulk_work(self):
        self.goal.update(mode="extend", preserve=["save_notes"])
        self.spec["scope"] = dict(agreed=2, planned=11, unit="albums")
        self.assertIn("scope", self.kinds(self.review()))
        self.spec["scope"]["agreed"] = 11
        self.assertEqual("passed", self.review()["status"])

    def test_project_decisions_have_provenance_revisions_and_withdrawals(self):
        self.goal.update(mode="extend", preserve=["save_notes"])
        event = dict(key="nav", kind="maintainer", source="user_relay", summary="合并入口",
                     requirements=["shared_progress"])
        self.product.record(self.repo, self.memory, event)
        self.assertNotIn("shared_progress", self.review()["requirements"])
        self.product.record(self.repo, self.memory, event, confirmed=True)
        result = self.review()
        self.assertIn("shared_progress", result["requirements"])
        self.assertEqual("user_relay", result["lessons"][0]["source"])
        event.update(summary="改用两个入口", requirements=["keep_shortcut"])
        self.product.record(self.repo, self.memory, event, confirmed=True)
        self.assertNotIn("shared_progress", self.review()["requirements"])
        other = self.home / "other"
        self.git("clone", "-q", "--no-local", ".", str(other))
        self.assertFalse(self.product.review(other, self.base, self.spec, self.memory)["lessons"])
        self.product.withdraw(self.repo, self.memory, "nav")
        self.assertNotIn("keep_shortcut", self.review()["requirements"])

    def test_sources_must_support_the_item_and_batch_needs_a_sample(self):
        self.goal.update(mode="extend", preserve=["save_notes"])
        item = dict(id="song", scope="item", source="interview#p3", source_scope="album")
        self.spec.update(content=[item], batch=dict(count=24))
        self.assertTrue({"source", "sample"} <= self.kinds(self.review()))
        item.update(source_scope="item")
        self.spec["batch"].update(sample="cover-v2", approved="cover-v1")
        self.assertIn("sample", self.kinds(self.review()))
        self.spec["batch"]["approved"] = "cover-v2"
        self.assertEqual("passed", self.review()["status"])
        item["source"] = ""
        self.assertIn("source", self.kinds(self.review()))

    def test_preference_is_advice_never_permission(self):
        self.product.record(self.repo, self.memory,
                            dict(key="palette", kind="preference", source="user",
                                 summary="低饱和，保留轮廓"), confirmed=True)
        result = self.review()
        self.assertIn("低饱和", result["report"])
        self.assertEqual("review_required", result["status"])
        with self.assertRaises(ValueError):
            self.product.record(self.repo, self.memory,
                                dict(key="other", kind="preference", source="user",
                                     summary="demo", push=True), confirmed=True)

    def test_reject_unknown_baseline_and_incomplete_intent(self):
        with self.assertRaises(ValueError):
            self.product.review(self.repo, "HEAD", self.spec)
        self.goal["action"] = []
        with self.assertRaises(ValueError):
            self.review()

    def test_cli_reports_review_and_does_not_change_git(self):
        spec = self.home / "intent.json"
        spec.write_text(json.dumps(self.spec))
        p = subprocess.run([sys.executable, "-IB", self.product.__file__, "review",
                            "--repo", self.repo, "--base", self.base, "--spec", spec],
                           capture_output=True, text=True)
        self.assertEqual(1, p.returncode, p.stderr)
        self.assertEqual("review_required", json.loads(p.stdout)["status"])
        self.assertFalse(self.git("status", "--porcelain"))


if __name__ == "__main__":
    unittest.main()
