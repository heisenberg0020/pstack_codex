import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import doctor


class ContextContracts(unittest.TestCase):
    def test_no_accidental_agent_surfaces(self):
        from context_lint import violations
        for name in ("AGENTS.md", ".cursor/rules/retry.mdc", ".cursorrules", "nested/CLAUDE.md",
                     ".github/copilot-instructions.md", "vendor/pstack/skills/a/SKILL.md",
                     "docs/design.rst", ".agents/skills/x/agents/openai.yaml"):
            with self.subTest(name=name):
                self.assertTrue(list(violations(name, b"x" * 10000)))
        self.assertFalse(list(violations("tools/verify.py", b"x" * 10000)))
        self.assertFalse(list(violations("AGENTS.md", b"ok")))
        self.assertTrue(list(violations("README.md", b"[guide](docs/lost.md)")))

    def test_pinned_plugin_export_and_corruption(self):
        with TemporaryDirectory() as temp:
            repo = Path(temp)
            def git(*args):
                return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()
            git("init", "-q", "--template=")
            (repo / "script").write_text("echo ok")
            (repo / "script").chmod(0o755)
            (repo / "SKILL.md").write_text("fixture")
            git("add", ".")
            oid = git("write-tree")
            dest = repo / "output"
            doctor.export_plugin(repo, oid, dest)
            self.assertEqual(doctor.source_tree(dest).hex(), oid)
            with self.assertRaises(FileExistsError):
                doctor.export_plugin(repo, oid, dest)
            with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                doctor.export_plugin(repo, "0" * 40, repo / "missing")
            self.assertFalse((repo / "missing").exists())

    def test_example_contracts_are_executable(self):
        import acceptance
        import product_review
        examples = ROOT / "examples/product"
        def data(name):
            return json.loads((examples / (name + ".json")).read_text())
        plan = data("acceptance")
        names = acceptance.validate(plan)
        self.assertEqual([g["id"] for g in plan["product"]["goals"]],
                         [g["id"] for g in data("intent")["goals"]])
        for goal in plan["product"]["goals"]:
            self.assertFalse(set([goal["id"], *goal["preserve"]]) - names)
        with TemporaryDirectory() as temp:
            db = Path(temp) / "notes.sqlite"
            for example in ("decision", "preference"):
                product_review.record(ROOT, db, data(example), confirmed=True)
            self.assertEqual(len(product_review.notes(ROOT, db)[0]), 2)
