"""Integration contract for verification against moving Git inputs."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))


class Acceptance(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = self.root / "demo"
        self.repo.mkdir()
        self.git("init", "--template=", "-b", "main")
        (self.repo / "reader.py").write_text("screen = 'Reading'\nprogress = 2\ndef visit(): return progress\n")
        self.commit()
        self.base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "topic")
        (self.repo / "new").touch()
        self.commit()
        self.head = self.git("rev-parse", "HEAD")
        self.config = self.root / "checks.json"
        self.out = self.root / "proof"
        self.spec = dict(product=dict(goals=[dict(id="reader", entry=["Reading"], action=["visit"],
                                                  state=["progress"], mode="extend", preserve=["keep"])]),
                         checks={"reader": [sys.executable, "-c", "assert open('new')"],
                                 "keep": [sys.executable, "-c", "import reader; assert reader.visit()==2"]})
        self.save()

    def git(self, *args):
        return subprocess.check_output(["git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false",
                                        "-c", "user.name=Test", "-c", "user.email=t@example.test", *args],
                                       cwd=self.repo).decode().strip()

    def commit(self):
        self.git("add", ".")
        self.git("commit", "-qm", "demo")

    def save(self):
        self.config.write_text(json.dumps(self.spec))

    def verify(self, **kw):
        import acceptance
        return acceptance.verify(self.repo, "refs/heads/main", "HEAD", self.config, self.out, **kw)

    def test_exact_candidate_only_and_regression(self):
        r = self.verify()
        self.assertEqual("passed", r["status"])
        self.assertEqual({"reader": "fixed", "keep": "preserved"}, r["checks"])
        self.assertEqual(self.head, r["head"])
        self.assertFalse(r["approved"])
        (self.repo / "reader.py").write_text("def visit(): return 0\n")
        self.commit()
        self.assertEqual("stale", self.verify(reuse=True)["status"])
        self.assertEqual("regressed", self.verify()["checks"]["keep"])
        self.assertEqual("failed", self.verify(reuse=True)["status"])

    def test_upstream_and_config_invalidate_proof(self):
        self.assertEqual("passed", self.verify()["status"])
        self.spec["checks"].pop("keep")
        self.save()
        self.assertEqual("stale", self.verify(reuse=True)["status"])
        self.assertIn("keep", self.verify()["missing"])
        self.assertNotEqual("passed", self.verify(reuse=True)["status"])
        self.git("checkout", "-q", "main")
        (self.repo / "added").touch()
        self.commit()
        self.git("checkout", "-q", "topic")
        self.assertEqual("stale", self.verify(reuse=True)["status"])
        self.assertEqual("sync_required", self.verify()["status"])
        self.assertFalse(self.git("status", "--porcelain"))

    def test_recheck_artifacts_and_online_input_scope(self):
        self.spec["online"] = ["resume"]
        self.save()
        first = self.verify()
        self.assertEqual("awaiting_online", first["status"])
        attested = dict(proof=first["proof"], results={"resume": "passed"})
        self.assertEqual("passed", self.verify(online=attested)["status"])
        with self.assertRaises(ValueError):
            self.verify(online=dict(attested, cookie="private"))
        with self.assertRaises(ValueError):
            self.verify(online=dict(attested, proof="0"*64))
        (self.out / "report.json").write_text("{}")
        self.assertEqual("stale", self.verify(reuse=True)["status"])

    def test_overlap_and_missing_coverage_never_green(self):
        self.spec["product"]["goals"][0]["mode"] = "new"
        self.save()
        self.assertEqual("review_required", self.verify()["status"])
        self.spec.pop("checks")
        self.save()
        self.assertNotEqual("passed", self.verify()["status"])

    def test_queue_and_large_candidate(self):
        import engineering_lead
        (self.repo / "media").write_bytes(os.urandom(4_000_001))
        self.commit()
        task = dict(kind="acceptance", id="trial", head=self.git("rev-parse", "HEAD"),
                    repo="demo", map=self.config.name, base="refs/heads/main")
        plan = self.root / "plan.json"
        plan.write_text(json.dumps(dict(tasks=[task])))
        args = engineering_lead.parse(["--plan", str(plan), "--out", str(self.out)])
        self.assertEqual("passed", engineering_lead.run(args)["status"])
        self.git("update-ref", "refs/heads/main", self.head)
        self.assertNotEqual("passed", engineering_lead.run(args)["status"])


if __name__ == "__main__":
    unittest.main()
