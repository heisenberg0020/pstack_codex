"""Exercise the replay CLI against disposable Git objects without checking them out."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

TOOL = Path(__file__).resolve().parents[1] / "tools/cloud_replay.py"
MAP = dict(editable=["cart.py"], control=["python3", "smoke.py"],
           regression=["python3", "regression.py"], expected_failure="wrong total")
ORIGINAL = "def total(q): return 7 * int(q[0])\n"
FIXED = "def total(q): return 7 * int(q)\n"
SMOKE = """import os
from cart import total
assert 'GH_TOKEN' not in os.environ and 'GITHUB_TOKEN' not in os.environ
assert total('4') == 28
print('single quantity OK')
"""
TEST = """from cart import total
import sys
if total('12') != 84:
    print('wrong total', file=sys.stderr)
    sys.exit(1)
print('multi-digit quantity OK')
"""


class CloudReplayTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.repo = self.root / "checkout"
        self.repo.mkdir()
        self.git("init", "--object-format=sha1", "-q")
        self.before = self.commit(ORIGINAL)
        self.after = self.commit(FIXED, self.before)
        self.config = self.root / "map.json"
        self.out = self.root / "result"
        self.index = 0

    def git(self, *args, data=""):
        env = {"PATH": os.environ["PATH"], "HOME": str(self.root), "TMPDIR": str(self.root),
               "GIT_CONFIG_NOSYSTEM": "1"}
        return subprocess.check_output(["git", "-c", "user.name=Fixture",
            "-c", "user.email=replay@example.invalid", *args], cwd=self.repo, env=env,
            input=data, text=True, timeout=20, stderr=subprocess.PIPE).strip()

    def commit(self, cart, *parents, control=SMOKE, test=TEST, mode="100644", extra=False):
        files = {"cart.py": (cart, mode), "smoke.py": (control, "100644"), "regression.py": (test, "100644")}
        if extra:
            files["other.py"] = ("", "100644")
        entries = ""
        for path, (text, kind) in files.items():
            oid = self.git("hash-object", "-w", "--stdin", data=text)
            entries += f"{kind} blob {oid}\t{path}\n"
        tree = self.git("mktree", data=entries)
        return self.git("commit-tree", tree, *(v for p in parents for v in ("-p", p)), data="fixture\n")

    def invoke(self, *, before=None, after=None, config=MAP, success=False, output=None):
        self.index += 1
        self.config.write_text(json.dumps(config))
        path = output or self.out / str(self.index)
        proc = subprocess.run([sys.executable, "-IB", TOOL, "--repo", self.repo, "--map", self.config,
                               "--before", before or self.before, "--after", after or self.after, "--out", path],
                              capture_output=True, text=True, timeout=30,
                              env={**os.environ, "GH_TOKEN": "not-for-test", "GITHUB_TOKEN": "not-for-test"})
        self.assertEqual(proc.returncode, 0 if success else 1, proc.stderr)
        if output:
            self.assertEqual(json.loads(proc.stderr)["status"], "blocked")
            return
        result = json.loads(proc.stdout)
        self.assertEqual(result["status"], "passed" if success else "failed")
        self.assertEqual(Path(result["report"]), path / "report.json")
        self.assertEqual(list(path.iterdir()), [path / "report.json"])
        return json.loads((path / "report.json").read_bytes())

    def test_applies_real_patch_and_verifies_clean_after_without_touching_checkout(self):
        marker = self.repo / "cart.py"
        marker.write_text("uncommitted working copy")
        report = self.invoke(success=True)
        self.assertEqual(marker.read_text(), "uncommitted working copy")
        self.assertFalse((self.repo / ".git/index").exists())
        self.assertEqual(report["before"], self.before)
        self.assertEqual(report["after"], self.after)
        self.assertEqual(report["files"], ["cart.py"])
        self.assertTrue(report["patched_tree_matches_after"])
        self.assertEqual(report["after_tree"], self.git("rev-parse", self.after + "^{tree}"))
        self.assertRegex(report["patch_sha256"], "^[0-9a-f]{64}$")
        self.assertEqual(report["checks"]["before"]["regression"]["exit"], 1)
        for stage in ("before", "patched", "after"):
            self.assertEqual(report["checks"][stage]["control"]["exit"], 0)
        self.assertEqual(report["checks"]["patched"], report["checks"]["after"])
        self.assertEqual(report["checks"]["after"]["regression"]["stdout"], "multi-digit quantity OK\n")

    def test_only_direct_single_parent_and_exact_commits(self):
        self.invoke(before=self.before[:10])
        self.invoke(after=self.commit(FIXED, self.after))
        self.invoke(after=self.commit(FIXED, self.before, self.after))
        self.invoke(after=self.commit(ORIGINAL, self.before))

    def test_changes_to_tests_extra_files_modes_and_symlinks_are_blocked(self):
        for kwargs in (dict(test="print('OK')"), dict(control="pass"), dict(extra=True),
                       dict(mode="100755"), dict(mode="120000")):
            with self.subTest(kwargs=kwargs):
                self.assertFalse(self.invoke(after=self.commit(FIXED, self.before, **kwargs))["checks"])
        for config in (dict(MAP, editable=["regression.py", "cart.py"]),
                       dict(MAP, control=["python3", "../smoke.py"]), dict(MAP, control=["sh", "-c", "true"])):
            self.assertFalse(self.invoke(config=config)["checks"])

    def test_failure_must_match_and_original_suite_must_pass(self):
        self.invoke(config=dict(MAP, expected_failure="other failure"))
        self.invoke(after=self.commit("def total(q): return 28\n", self.before))
        regression = self.invoke(after=self.commit("def total(q): return 84\n", self.before))
        self.assertNotEqual(regression["checks"]["patched"]["control"]["exit"], 0)
        bad = self.commit(ORIGINAL, control="assert False\n")
        result = self.invoke(before=bad, after=self.commit(FIXED, bad, control="assert False\n"))
        self.assertNotIn("patched", result["checks"])
        self.invoke(before=self.after, after=self.commit(FIXED + "\n", self.after))

    def test_tests_cannot_change_archived_files(self):
        control = SMOKE + "open('cart.py', 'a').write('\\n')\n"
        bad = self.commit(ORIGINAL, control=control)
        result = self.invoke(before=bad, after=self.commit(FIXED, bad, control=control))
        self.assertIn("changed the archived tree", result["reason"])

    def test_never_overwrite_output_or_write_into_checkout(self):
        self.invoke(output=self.repo / "evidence")
        self.assertFalse((self.repo / "evidence").exists())
        self.out.mkdir()
        note = self.out / "report.json"
        note.write_text("prior receipt")
        self.invoke(output=self.out)
        self.assertEqual(note.read_text(), "prior receipt")


if __name__ == "__main__":
    unittest.main()
