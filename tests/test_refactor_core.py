"""Behavior at the boundaries between discovery, verification and packaging."""
import ast
from graphlib import TopologicalSorter
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
sys.path[:0] = [str(TOOLS), str(ROOT / "tests")]
import acceptance
import app_trial
from context_lint import violations
import product_review
import test_acceptance


class Relationships(unittest.TestCase):
    def check(self, program, expected, handler="openBook"):
        goal = dict(id="reader", entry=["书架"], action=[handler], state=["loadProgress"],
                    mode="extend", preserve=["keep"])
        files = [("menu.ts", f"menu.add('书架', {handler})"), *program]
        with patch.object(product_review, "snapshot", side_effect=lambda *_: iter(files)):
            result = product_review.review(ROOT, "a"*40, dict(goals=[goal]))
            found = product_review.discover(ROOT, "a"*40, "书架")
        self.assertEqual("passed" if expected else "review_required", result["status"])
        self.assertEqual(expected, any(s["name"] == "loadProgress" for s in found["state"]))

    def test_same_file_is_not_a_relationship(self):
        for gap in (1, 160):
            with self.subTest(gap=gap):
                self.check([("a.ts", "function openBook() { showBook() }" + "\n"*gap +
                             "function unrelated() { loadProgress() }")], False)

    def test_actual_handler_across_modules(self):
        self.check([("book.ts", "export function openBook() {\n loadProgress()\n}")], True)

    def test_ambiguous_handler_is_not_confirmed(self):
        self.check([("book.ts", "function openBook(){loadProgress()}"),
                    ("other.ts", "function openBook(){showBook()}")], False)


class Verification(unittest.TestCase):
    setUp = test_acceptance.Acceptance.setUp
    git = test_acceptance.Acceptance.git
    commit = test_acceptance.Acceptance.commit
    save = test_acceptance.Acceptance.save
    verify = test_acceptance.Acceptance.verify

    def identity(self, changed=None):
        # Simulate alternate implementation bytes without touching the checkout.
        digest = app_trial.digest
        def read(path):
            if path.name == changed:
                return "changed:" + changed
            return digest(path)
        with patch.object(app_trial, "digest", read):
            return acceptance.inputs(self.repo, self.base, self.head, self.config, None, None, None)[0]

    def test_command_only_ignores_desktop_driver(self):
        self.assertEqual(self.identity(), self.identity("desktop_qa.cjs"))

    def test_product_rules_and_readers_invalidate_results(self):
        for name in ["product_review.py", "engineering_memory.py", "source_policy.py", "project_qa.py"]:
            with self.subTest(name=name):
                self.assertNotEqual(self.identity(), self.identity(name))

    def test_media_evidence_depends_on_actual_reader(self):
        self.spec["desktop"] = dict(entry="main.cjs", steps=[dict(op="visible", selector="h1", check="title")])
        self.save()
        for name in ["desktop_qa.cjs", "benny_browser.py"]:
            with self.subTest(name=name):
                self.assertNotEqual(self.identity(), self.identity(name))

    def test_pair_verdicts(self):
        table = {(0, 0): "preserved", (0, 1): "regressed", (1, 0): "fixed",
                 (1, 1): "unresolved", (2, 0): "unverified", (0, 3): "unverified"}
        commands = {f"c{i}":[sys.executable, "-c",
                    f"import os;raise SystemExit({a} if os.getenv('PSTACK_SIDE')=='original' else {b})"]
                    for i, (a,b) in enumerate(table)}
        commands["only"] = [sys.executable, "-c", "pass"]
        out = self.root / "commands"
        out.mkdir()
        result = acceptance.command_checks(self.repo, dict(checks=commands, candidate_only=["only"]),
                                            dict(original=self.base, candidate=self.head), out, {})
        self.assertEqual(result, {**{f"c{i}":v for i,v in enumerate(table.values())}, "only":"candidate_passed"})


class Contracts(unittest.TestCase):
    def test_human_docs_and_agent_surfaces(self):
        for name in ["docs/design.rst","CHANGELOG.md","docs/usage.mdx"]:
            self.assertFalse(list(violations(name, b"overview")))
        for name in ["nested/AGENTS.md","CLAUDE.md","skills/x/SKILL.md",
                     ".cursor/rules/retry.mdc",".github/copilot-instructions.md"]:
            self.assertTrue(list(violations(name, b"rule")))

    def test_imports_are_acyclic_including_delayed_imports(self):
        graph = {}
        for p in TOOLS.glob("*.py"):
            modules = set()
            for node in ast.walk(ast.parse(p.read_text())):
                if isinstance(node, ast.Import):
                    modules.update(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom):
                    modules.add(node.module)
            graph[p.stem] = modules
        list(TopologicalSorter({k:v & graph.keys() for k,v in graph.items()}).static_order())

    def test_core_works_without_lab_or_repair_tooling(self):
        with tempfile.TemporaryDirectory() as home:
            core = Path(home) / "tools"
            shutil.copytree(TOOLS, core, ignore=shutil.ignore_patterns("*lab*.py", "lead_pr.py",
                            "benny_case.py", "arena*.py", "benny_watch.py"))
            for name in ("app_trial", "product_review", "acceptance", "lead_fork"):
                result = subprocess.run([sys.executable,"-IB",core/(name+".py"),"--help"],
                                        cwd=home, capture_output=True, text=True)
                self.assertEqual(0, result.returncode, result.stderr)

    def test_no_extra_history_or_duplicate_prototype_in_delivery(self):
        ci = (ROOT / ".github/workflows/poteto.yml").read_text()
        self.assertNotIn("multi-check.cjs", ci)
        self.assertNotIn("test_replay.py", (TOOLS / "relay.py").read_text())
        self.assertIn("tools/verify.py", (TOOLS / "relay.py").read_text())

    def test_all_tests_discovered_in_prs(self):
        ci = (ROOT / ".github/workflows/contracts.yml").read_text()
        self.assertIn("unittest discover -s tests", ci)
        self.assertNotIn("test_${suite}", ci)

    def test_default_checkout_has_no_unused_assets(self):
        package = ROOT / "vendor/pstack"
        self.assertFalse((package / "skills/statechart").exists())
        self.assertEqual(["router.jpg"], [p.name for p in (package/"docs/guide/images").glob("*.jpg")])
        self.assertTrue((package / "LICENSE").is_file())


if __name__ == "__main__":
    unittest.main()
