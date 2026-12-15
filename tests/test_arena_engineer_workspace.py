"""Exercise the extended engineering CLI at its provider and evidence boundaries."""
from contextlib import chdir, redirect_stderr, redirect_stdout
from io import StringIO
import json
import subprocess
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import arena_engineer as engineer

ARENA = ROOT / "examples/arena"
FEEDBACK = ROOT / "examples/feedback"
NODE_MAP = json.loads((FEEDBACK / "node/project.json").read_text())
WEB_MAP = json.loads((FEEDBACK / "web/project.json").read_text())
ENTRY = NODE_MAP["entry"]
WEB_ENTRY = WEB_MAP["editable"][0]


def read(path):
    return json.loads(path.read_text())


def output(text, exit_code=0):
    return {"stdout": text, "stderr": "", "exit": exit_code}


def evidence(value):
    return {"symptom": [output(value)] * 2, "control": output("$14"), "suite": output("OK")}


def edit(path, old, new):
    return {"action": "edit_and_test", "edits": [{"path": path, "old": old, "new": new}]}


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(TemporaryDirectory()))
        self.out = self.temp / "evidence"
        self.map = self.temp / "map.json"
        self.map.write_text(json.dumps(NODE_MAP))
        self.brief = ARENA / "cart.json"
        self.api = self.enterContext(patch("arena_engineer.api.complete"))

    def invoke(self, *flags, replay=False):
        stream = StringIO()
        args = ["--map", str(self.map), "--brief", str(self.brief),
                "--replay" if replay else "--out", str(self.out), *flags]
        with redirect_stdout(stream), redirect_stderr(stream):
            code = engineer.main(args)
        result = json.loads(stream.getvalue())
        self.assertEqual(code, 0 if result["status"] in ("ready_for_review", "replay_passed") else 1)
        return result

    def respond(self, *answers):
        self.api.side_effect = [
            {"model": engineer.MODEL, "id": f"response-{i}", "content": json.dumps(value), "usage": {}}
            for i, value in enumerate(answers)
        ]

    def prompt(self, index):
        return json.loads(self.api.call_args_list[index].args[2])

    def test_large_checkout_only_exposes_bounded_matches_and_selected_lines(self):
        repo = self.temp / "checkout"
        repo.mkdir()
        large = "manual.txt"
        extra = [f"module{i}.py" for i in range(45)]
        for name in NODE_MAP["editable"] + NODE_MAP["support"]:
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_bytes((ROOT / name).read_bytes())
        for name in extra:
            (repo / name).write_text("x = 1")
        (repo / large).write_text("x" * (engineer.MAX_READ + 1))
        for args in (["init", "-q", "--template="], ["add", "."],
                     ["-c", "user.name=Test", "-c", "user.email=test@example.org",
                      "-c", "commit.gpgsign=false", "commit", "-qm", "fixture"]):
            subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=repo, check=True)
        self.enterContext(chdir(repo))
        mapped = NODE_MAP["support"] + [large] + extra
        self.map.write_text(json.dumps({**NODE_MAP, "support": mapped}))
        self.respond({"action": "search", "query": "Number(quantity[0])"},
                     {"action": "read", "paths": [large]},
                     {"action": "read_lines", "path": ENTRY, "start": 2, "end": 2},
                     edit(ENTRY, "module.exports", "exports"),
                     edit(ENTRY, "quantity[0]", "quantity"))
        with patch("arena_engineer.exercise", side_effect=[evidence("$7"), evidence("$84\n")]):
            result = self.invoke("--live")
        self.assertEqual(result["status"], "ready_for_review")
        self.assertGreater(len(result["patched_files"]), 40)
        self.assertEqual(self.prompt(0)["sources"], {})
        hits = self.prompt(1)["feedback"]["evidence"]["matches"]
        self.assertEqual([(item["path"], item["line"]) for item in hits], [(ENTRY, 2)])
        self.assertEqual(self.prompt(2)["feedback"]["status"], "read_too_large")
        self.assertEqual(self.prompt(3)["sources"], {ENTRY: "const total = quantity => 7 * Number(quantity[0]);\n"})
        self.assertEqual(self.prompt(4)["feedback"]["status"], "invalid_action")
        for call in self.api.call_args_list:
            self.assertNotIn(NODE_MAP["repository"], call.args[2])
            self.assertNotIn(str(ROOT), call.args[2])
            self.assertNotIn("examples/feedback/web/cart.js", call.args[2])

    def test_invalid_scope_and_actions_do_not_run_project_commands(self):
        self.respond({"action": "search", "query": "cart", "root": ".."},
                     {"action": "read_lines", "path": "README.md", "start": 1, "end": 1},
                     {"action": "read_lines", "path": ENTRY, "start": True, "end": 2},
                     {"action": "read_lines", "path": ENTRY, "start": 1, "end": 401},
                     {"action": "probe_web", "steps": [{"op": "click", "selector": "#a"}]},
                     {"action": "build", "command": "echo nope"})
        with patch("arena_engineer.exercise", return_value=evidence("$7")) as exercise:
            self.assertEqual(self.invoke("--live")["status"], "budget_exhausted")
        exercise.assert_called_once()
        for index in range(1, 7):
            self.assertEqual(read(self.out / f"round-{index:02d}/action.json")["status"], "invalid_action")

    def test_build_must_be_a_separate_mapped_script(self):
        for build in (["sh", "-c", "echo wrong"], [ENTRY], [NODE_MAP["tests"][0]],
                      ["unmapped.py"], ["tools/doctor.py", "--help"], ["README.md"]):
            self.map.write_text(json.dumps({**NODE_MAP, "support": [
                *NODE_MAP["support"], "tools/doctor.py", "README.md"], "build": build}))
            self.assertEqual(self.invoke("--live")["status"], "blocked", build)
        self.assertFalse(self.out.exists())
        self.api.assert_not_called()

    def test_build_failure_stops_baseline_and_is_actionable_on_candidate(self):
        self.map.write_text(json.dumps({**NODE_MAP, "support": [*NODE_MAP["support"], "tools/doctor.py"],
                                        "build": ["tools/doctor.py"]}))
        failed = output("syntax error", 1)
        with patch("arena_engineer.run_script", return_value=failed), patch("arena_engineer.exercise") as run:
            self.assertEqual(self.invoke("--live")["status"], "baseline_failed")
        run.assert_not_called()
        self.api.assert_not_called()
        self.out = self.temp / "retry"
        self.respond({"action": "read", "paths": [ENTRY]}, edit(ENTRY, "quantity[0]", "quantity["),
                     edit(ENTRY, "quantity[", "quantity"))
        with patch("arena_engineer.run_script", side_effect=[output("OK"), failed, output("OK")]), \
                patch("arena_engineer.exercise", side_effect=[evidence("$7"), evidence("$84\n")]):
            self.assertEqual(self.invoke("--live")["status"], "ready_for_review")
        self.assertEqual(self.prompt(2)["feedback"], {"status": "build_failed", "evidence": {"build": failed}})
        self.assertIn("Number(quantity[)", self.prompt(2)["sources"][ENTRY])
        self.assertEqual(read(self.out / "round-02/test.json"), {"build": failed})
        self.assertTrue(read(self.out / "round-03/action.json")["checks"]["build"])
        with patch("arena_engineer.run_script", side_effect=[output("OK"), failed]), \
                patch("arena_engineer.exercise", return_value=evidence("$7")):
            self.assertEqual(self.invoke(replay=True)["status"], "replay_evidence_mismatch")

    def web(self):
        self.map.write_text(json.dumps(WEB_MAP))
        self.brief = ARENA / "web.json"

        def exercise(files, project, plan, media):
            wrong = "qty.value[0]" in files[WEB_ENTRY]
            price = "$7" if wrong else "$84"
            if media:
                media.mkdir()
                (media / "screenshot.png").write_bytes(b"\x89PNG\r\n\x1a\n" + price.encode() * 100)
                (media / "video.webm").write_bytes(b"\x1aE\xdf\xa3" + price.encode() * 100)
            return evidence(price)

        return self.enterContext(patch("arena_engineer.exercise", side_effect=exercise))

    def test_scripted_web_replay_checks_media_and_cannot_fill_an_arena_seat(self):
        self.web()
        with patch("arena_engineer.observe", return_value=output("$21")):
            result = self.invoke("--scripted", str(ARENA / "web-actions.json"))
        self.assertEqual((result["status"], result["rounds"], result["calls"]), ("ready_for_review", 4, 0))
        self.assertEqual(read(self.out / "round-03/probe.json")["observation"], output("$21"))
        self.assertFalse(list(self.out.glob("round-*/receipt.json")))
        self.assertFalse(list(self.out.glob("round-*/request.json")))
        self.assertEqual(self.invoke(replay=True)["status"], "replay_passed")
        self.assertEqual(self.invoke("--arena-run", str(self.temp), replay=True)["status"], "blocked")
        media = self.out / "after.media/video.webm"
        media.write_bytes(media.read_bytes() + b"tampered")
        self.assertEqual(self.invoke(replay=True)["status"], "replay_evidence_mismatch")
        self.api.assert_not_called()

    def test_web_probe_blocks_script_steps_and_sends_text_only(self):
        self.web()
        actions = read(ARENA / "web-actions.json")
        self.respond({"action": "probe_web", "steps": [{"op": "eval", "selector": "#qty"}]}, *actions)
        with patch("arena_engineer.observe", return_value=output("$21")) as observe:
            self.assertEqual(self.invoke("--live")["status"], "ready_for_review")
        observe.assert_called_once()
        self.assertEqual(self.prompt(1)["feedback"]["status"], "invalid_action")
        self.assertEqual(self.prompt(-1)["feedback"]["evidence"], output("$21"))
        for call in self.api.call_args_list:
            self.assertNotIn("video.webm", call.args[2])
            self.assertNotIn("screenshot.png", call.args[2])

    def test_offline_build_and_corrected_patch_in_real_python_sandbox(self):
        files = {"app.py": "print('$' + str(7 * int(input()[0])))\n",
                 "build.py": "import pathlib, os\nassert 'ENGINEER_SECRET' not in os.environ\n"
                             "compile(pathlib.Path('app.py').read_text(), 'app.py', 'exec')\n",
                 "smoke.py": "print('OK')\n"}
        config = dict(repository="demo/demo", editable=["app.py"], support=["smoke.py", "build.py"],
                      entry="app.py", build=["build.py"], tests=["smoke.py"])
        self.map.write_text(json.dumps(config))
        script = self.temp / "commands.json"
        script.write_text(json.dumps([{"action": "read", "paths": ["app.py"]},
                                      edit("app.py", "input()[0]", "input()["),
                                      edit("app.py", "input()[", "input()")]))
        try:
            engineer.run_script(files, ["build.py"], "", "python")
        except RuntimeError as error:
            if any(reason in str(error) for reason in ("sandbox_apply: Operation not permitted",
                    "requires bubblewrap", "Creating new namespace failed", "No permissions to create new namespace")):
                self.skipTest(str(error))
            raise
        with patch("arena_engineer.snapshot", return_value=files), patch.dict("os.environ", ENGINEER_SECRET="hidden"):
            self.assertEqual(self.invoke("--scripted", str(script))["status"], "ready_for_review")
            self.assertIn("SyntaxError", read(self.out / "round-02/test.json")["build"]["stderr"])
            self.assertEqual(self.invoke(replay=True)["status"], "replay_passed")
        self.api.assert_not_called()


if __name__ == "__main__":
    unittest.main()
