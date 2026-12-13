"""Small, independent projects. No network, credentials or real model calls."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples/lab"
sys.path.insert(0, str(ROOT / "tools"))
import engineering_lab as lab
import engineering_lab_env as env


def fixture(tmp, lang):
    repo = tmp / "app"
    shutil.copytree(EXAMPLES / lang, repo, ignore=shutil.ignore_patterns("__pycache__"))
    for cmd in (["init", "-q"], ["add", "."], ["-c", "user.name=test", "-c", "user.email=test@example.org",
                                             "-c", "commit.gpgsign=false", "commit", "-qm", "Test app"]):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True,
                       env=dict(PATH=os.environ["PATH"], HOME=str(tmp), GIT_CONFIG_NOSYSTEM="1"))
    return repo


def command(repo, lang, *rest):
    args = ["--repo", repo, "--input", EXAMPLES / (lang + ".json"), *rest]
    return lab.run(lab.options(list(map(str, args))))


class LabTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.out = self.tmp / "result"

    def test_protected_paths_and_ambiguous_entries(self):
        files = {"cli.py": "", "tests/test_x.py": ""}
        self.assertEqual(env.detect(files, {})["entry"], "cli.py")
        for spec in ({"editable": ["tests/test_x.py"]}, {"create": ["../bad.py"]},
                     {"tests": ["cli.py"]}):
            with self.assertRaises(ValueError):
                env.detect(files, spec)
        with self.assertRaises(ValueError):
            env.detect({**files, "main.py": ""}, {})
        with self.assertRaises(ValueError):
            lab.actions({"action": "shell", "cmd": "echo hello"})

    def test_model_approval_and_sensitive_text(self):
        repo = fixture(self.tmp, "python")
        head = lab.git(repo, "rev-parse", "HEAD").strip()
        with self.assertRaisesRegex(ValueError, "explicit"):
            env.load(repo, head, {}, True)
        for p in ("src/credentials.json", ".env", "id/secret.py", "/etc/hosts", "a/../b.py"):
            self.assertFalse(env.safe(p))
        with self.assertRaisesRegex(ValueError, "private"):
            env.check_disclosure("password='not-for-egress'")
        with self.assertRaisesRegex(ValueError, "Read"):
            lab.apply({"cli.py": "x"}, [dict(path="cli.py", old="x", new="y")],
                      dict(editable=["cli.py"], create=[]), {})

    def test_npm_shell_fallback_requires_independent_assertions(self):
        manifest = dict(main="index.js", scripts=dict(pretest="lint", test="lint && mocha", posttest="report"))
        files = {"package.json": json.dumps(manifest), "index.js": "console.log('ok')",
                 "tests/helper.js": "require('assert')", "test.spec.js": "console.log('skip')"}
        with self.assertRaisesRegex(ValueError, "npm shell"):
            env.detect(files, {})
        files["tests/levels.test.js"] = "require('node:assert/strict').equal(1,1)"
        project = env.detect(files, {})
        self.assertEqual(project["tests"], ["tests/levels.test.js"])
        self.assertEqual(project["test_scope"], "independent_only")
        self.assertEqual(project["skipped_scripts"], ["scripts.pretest", "scripts.test", "scripts.posttest"])
        self.assertEqual(project["editable"], ["index.js"])
        manifest["scripts"]["build"] = "lint && echo unsafe"
        with self.assertRaisesRegex(ValueError, "npm shell"):
            env.detect({**files, "package.json": json.dumps(manifest)}, {})

    def test_shell_fallback_receipt(self):
        repo = fixture(self.tmp, "node")
        (repo/"tests/check.cjs").rename(repo/"tests/smoke.cjs")
        pkg = repo/"package.json"
        pkg.write_text(json.dumps(dict(main="src/main.cjs", scripts={"test": "mocha && lint"})))
        subprocess.run(["git", "-C", repo, "add", "."], check=True)
        subprocess.run(["git", "-C", repo, "-c", "user.name=test", "-c", "user.email=test@example.org",
                        "-c", "commit.gpgsign=false", "commit", "-qm", "Fixture"], check=True)
        spec = lab.spec_from(EXAMPLES / "node.json")
        spec.pop("files")
        inp = self.tmp / "request.json"
        inp.write_text(json.dumps(spec))
        args = ["--repo", str(repo), "--input", str(inp), "--out", str(self.out)]
        with patch.object(lab, "measure", return_value=dict(build=dict(exit=1))), patch.object(
                lab, "runtime", return_value=dict(driver="node")):
            result = lab.run(lab.options(args))
        self.assertEqual(result["skipped_scripts"], ["scripts.test"])
        self.assertEqual(result["test_scope"], "independent_only")
        self.assertEqual(result["selected_tests"], ["tests/smoke.cjs"])

    def test_pure_wheel_integrity(self):
        wheel = self.tmp / "calc-0.1-py3-none-any.whl"
        project = dict(driver="python", create=[])
        for name in ("dep.py", "../escape.py"):
            with zipfile.ZipFile(wheel, "w") as archive:
                archive.writestr(name, "VALUE = 15\n")
            package = dict(path=str(wheel), sha256=sha256(wheel.read_bytes()).hexdigest())
            if name == "dep.py":
                self.assertEqual(env.packages([package], project, {}), {"dep.py": "VALUE = 15\n"})
                with self.assertRaisesRegex(ValueError, "conflict"):
                    env.packages([package], project, {"dep.py": "existing"})
            else:
                with self.assertRaisesRegex(ValueError, "member"):
                    env.packages([package], project, {})
            with self.assertRaisesRegex(ValueError, "digest"):
                env.packages([{**package, "sha256": "0"*64}], project, {})

    def test_offline_model_protocol_retries_after_diagnostic(self):
        repo = fixture(self.tmp, "python")
        actions = json.loads((EXAMPLES / "python-actions.json").read_text())
        bad = dict(action="edit_and_test", edits=[dict(path="calc.py", old="return", new="return(")])
        good = dict(action="edit_and_test", edits=[dict(path="calc.py", old="return(", new="return "),
                                                  *actions[-1]["edits"]])
        turns = [*actions[:-1], bad, good]
        packets = []

        def model(model, prompt, raw, budget):
            self.assertEqual(budget, 4096)
            self.assertNotIn("server.py", raw)
            packets.append(json.loads(raw))
            return dict(model=model, content=json.dumps(turns[len(packets)-1]), id=str(len(packets)))

        def measure(files, libs, project, spec):
            if "sum(map" not in files["calc.py"]:
                return dict(build=dict(exit=1, stderr="diagnostic"))
            return dict(build=dict(exit=0), tests={"suite": dict(exit=0)},
                        examples=[dict(exit=0, stderr="", stdout=e["expected_stdout"]) for e in spec["examples"]])

        with patch.object(lab, "measure", side_effect=measure), patch.object(lab.api, "complete", side_effect=model):
            result = command(repo, "python", "--out", self.out, "--live", "--max-calls", 4)
            self.assertEqual(result["status"], "ready_for_review")
            self.assertEqual(packets[-1]["previous"]["build"]["stderr"], "diagnostic")
            self.assertEqual(command(repo, "python", "--replay", self.out)["status"], "replay_passed")
            self.assertEqual(len(packets), 4)
            (self.out / "candidate.patch").write_text("tampered")
            with self.assertRaisesRegex(ValueError, "patch"):
                command(repo, "python", "--replay", self.out)

    def test_model_failure_reserved_once(self):
        repo = fixture(self.tmp, "python")
        with patch.object(lab, "measure", return_value=dict(build=dict(exit=1))), patch.object(
                lab.api, "complete", side_effect=lab.api.DeepSeekError("offline")) as provider:
            report = command(repo, "python", "--out", self.out, "--live", "--max-calls", 2)
            self.assertEqual((report["status"], report["calls"]), ("request_failed", 1))
            self.assertTrue((self.out / "round-01/request.json").is_file())
            provider.assert_called_once()

    def test_python_and_node_sandbox(self):
        for lang in ("python", "node"):
            with self.subTest(lang=lang):
                if lang == "node" and not shutil.which("node"):
                    self.skipTest("Node unavailable")
                work = self.tmp / lang
                work.mkdir()
                repo = fixture(work, lang)
                out = work / "cli"
                try:
                    result = command(repo, lang, "--out", out, "--scripted", EXAMPLES / (lang+"-actions.json"))
                except RuntimeError as exc:
                    if "sandbox unavailable" in str(exc) or "requires bubblewrap" in str(exc):
                        self.skipTest(str(exc))
                    raise
                self.assertEqual(result["status"], "ready_for_review")
                self.assertEqual(command(repo, lang, "--replay", out)["status"], "replay_passed")
                self.assertFalse(lab.git(repo, "status", "--porcelain"))

    def test_python_standalone_function_runs(self):
        project = dict(driver="python", entry="main.py", tests=["test_count.py"])
        app = {"main.py": "import sys;print(len(sys.argv))\n",
               "test_count.py": "def test_example():\n    assert False, 'test body ran'\n"}
        try:
            results = env.suite(app, {}, project)
        except RuntimeError as exc:
            if "sandbox unavailable" in str(exc) or "requires bubblewrap" in str(exc):
                self.skipTest(str(exc))
            raise
        self.assertNotEqual(results["test_count.py"]["exit"], 0)
        self.assertIn("test body ran", results["test_count.py"]["stderr"])
        probe = env.invoke(app, {}, project, "script", target="main.py")
        self.assertEqual(probe["stdout"], "1\n")


if __name__ == "__main__":
    unittest.main()
