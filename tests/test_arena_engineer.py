"""Exercise the Arena Engineer CLI with scripted DeepSeek replies and test results."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import arena_engineer as engineer
import arena


ENTRY = "examples/feedback/node/cart.cjs"
SMOKE = "examples/feedback/node/smoke.cjs"
MAP = ROOT / "examples/feedback/node/project.json"
BRIEF = {"task": "Fix the CLI total for quantities with more than one digit.",
         "stdin": "12\n", "expected_stdout": "$84\n", "control_stdin": "4\n"}
OBSERVE = {"action": "read", "paths": [ENTRY, SMOKE]}


def observation(stdout, stderr="", exit_code=0):
    return {"exit": exit_code, "stdout": stdout, "stderr": stderr}


def measurements(stdout, control="$28\n", suite="OK\n"):
    return {"symptom": [observation(stdout)] * 2,
            "control": observation(control), "suite": observation(suite)}


def edit(old, new, path=ENTRY, **fields):
    return {"action": "edit_and_test", "edits": [{"path": path, "old": old, "new": new}], **fields}


class EngineerTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(TemporaryDirectory()))
        self.out = self.temp / "run"
        self.brief = self.temp / "brief.json"
        self.brief.write_text(json.dumps(BRIEF), encoding="utf-8")
        self.exercise = self.enterContext(patch("arena_engineer.exercise", return_value=measurements("$7\n")))
        self.complete = self.enterContext(patch("arena_engineer.api.complete"))

    def read(self, name):
        return json.loads((self.out / name).read_text(encoding="utf-8"))

    def invoke(self, *args, mode="--out"):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = engineer.main(["--map", str(MAP), "--brief", str(self.brief),
                                  mode, str(self.out), *args])
        return code, json.loads(stdout.getvalue() or stderr.getvalue())

    def respond(self, *actions):
        self.complete.side_effect = [
            {"id": f"response-{i}", "model": "deepseek-v4-pro", "usage": {"total_tokens": i},
             "content": json.dumps(action), "reasoning_content": "PRIVATE REASONING"}
            for i, action in enumerate(actions, 1)
        ]

    def test_offline_baseline_has_evidence_and_never_calls_provider(self):
        code, result = self.invoke()
        self.assertEqual((code, result["status"], result["calls"]), (0, "offline_ready", 0))
        self.assertEqual(result, self.read("result.json"))
        self.assertEqual(self.read("before.json"), measurements("$7\n"))
        self.assertFalse((self.out / "candidate.patch").exists())
        self.assertFalse(list(self.out.glob("round-*")))
        self.complete.assert_not_called()

    def test_mock_live_reads_repairs_runs_verification_and_corrects_failed_attempt(self):
        checkout = (ROOT / ENTRY).read_bytes()
        self.respond(OBSERVE, edit("quantity[0]", "quantity.slice(0, 1)"),
                     edit("quantity.slice(0, 1)", "quantity"))
        self.exercise.side_effect = [measurements("$7\n"), measurements("$7\n"), measurements("$84\n")]
        code, result = self.invoke("--live")
        self.assertEqual((code, result["status"], result["calls"]), (0, "ready_for_review", 3))
        self.assertEqual(self.read("before.json"), measurements("$7\n"))
        self.assertEqual(self.read("after.json"), measurements("$84\n"))
        self.assertEqual(self.read("round-02/test.json"), measurements("$7\n"))
        self.assertEqual(self.read("round-02/action.json")["checks"],
                         {"symptom": False, "control": True, "suite": True})
        self.assertEqual(self.read("round-03/receipt.json")["id"], "response-3")
        self.assertNotIn("PRIVATE REASONING", (self.out / "round-03/receipt.json").read_text())
        patch_text = (self.out / "candidate.patch").read_text()
        self.assertIn("+const total = quantity => 7 * Number(quantity);", patch_text)
        self.assertEqual(engineer.digest(patch_text), result["patch_sha256"])
        self.assertEqual((ROOT / ENTRY).read_bytes(), checkout)
        self.assertEqual(self.exercise.call_count, 3)
        self.assertIn("Number(quantity)", self.exercise.call_args.args[0][ENTRY])
        self.assertEqual(self.exercise.call_args.args[0][SMOKE], (ROOT / SMOKE).read_text())
        for number, call in enumerate(self.complete.call_args_list, 1):
            model, _, prompt, tokens = call.args
            self.assertEqual((model, tokens), ("deepseek-v4-pro", 4096))
            self.assertEqual(self.read(f"round-{number:02d}/request.json")["input_sha256"],
                             engineer.digest(prompt))
        first, second, third = [json.loads(call.args[2]) for call in self.complete.call_args_list]
        self.assertEqual(first["sources"], {})
        self.assertIn("Number(quantity[0])", second["sources"][ENTRY])
        self.assertIn("Number(quantity.slice(0, 1))", third["sources"][ENTRY])
        self.assertFalse(third["feedback"]["checks"]["symptom"])

    def test_actions_cannot_select_unmapped_files_arbitrary_commands_or_tests(self):
        self.respond({"action": "read", "paths": ["../outside.py"]}, OBSERVE,
                     {"action": "read", "paths": [ENTRY], "command": "not an allowed field"},
                     edit("quantity[0]", "quantity", command="not an allowed field"),
                     edit("assert.equal", "assert.notEqual", path=SMOKE),
                     {"action": "edit_and_test", "edits": [], "action_batch": [OBSERVE]})
        code, result = self.invoke("--live")
        self.assertEqual((code, result["status"], result["calls"]), (1, "budget_exhausted", 6))
        self.assertEqual(self.complete.call_count, 6)
        self.exercise.assert_called_once()
        for i in (1, 3, 4, 5, 6):
            self.assertEqual(self.read(f"round-{i:02d}/action.json")["status"], "invalid_action")
        self.assertFalse((self.out / "candidate.patch").exists())

    def test_regression_blocks_export_despite_fixed_symptom(self):
        self.respond(OBSERVE, edit("quantity[0]", "quantity"))
        self.exercise.side_effect = [measurements("$7\n"), measurements("$84\n", "$0\n", "changed\n")]
        code, result = self.invoke("--live", "--max-calls", "2")
        self.assertEqual((code, result["status"], result["calls"]), (1, "budget_exhausted", 2))
        self.assertEqual(self.read("round-02/action.json")["checks"],
                         {"symptom": True, "control": False, "suite": False})
        self.assertFalse((self.out / "candidate.patch").exists())

    def test_request_failure_is_reserved_without_retrying_or_leaking_error_text(self):
        def fail(*_):
            self.assertTrue((self.out / "round-01/request.json").exists())
            raise engineer.api.DeepSeekError("PRIVATE PROVIDER DATA")

        self.complete.side_effect = fail
        code, result = self.invoke("--live")
        self.assertEqual((code, result["status"], result["calls"]), (1, "request_failed", 1))
        self.assertFalse((self.out / "round-01/receipt.json").exists())
        self.assertFalse((self.out / "candidate.patch").exists())
        self.assertNotIn("PRIVATE PROVIDER DATA", (self.out / "result.json").read_text())
        self.assertEqual(self.invoke("--live")[0], 1)
        self.complete.assert_called_once()

    def test_fixed_baseline_and_bad_brief_do_not_call_provider(self):
        self.exercise.return_value = measurements("$84\n")
        self.assertEqual(self.invoke("--live")[1]["status"], "not_reproduced")
        self.complete.assert_not_called()
        self.out = self.temp / "bad-input"
        self.brief.write_text(json.dumps({**BRIEF, "extra": "foreign candidate's answer"}))
        self.assertEqual(self.invoke("--live")[1]["status"], "blocked")
        self.assertFalse(self.out.exists())
        self.exercise.assert_called_once()

    def test_budget_above_hard_limit_is_rejected_before_provider_or_tests(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            self.invoke("--live", "--max-calls", "7")
        self.assertEqual(error.exception.code, 2)
        self.assertFalse(self.out.exists())
        self.exercise.assert_not_called()
        self.complete.assert_not_called()

    def verified_run(self, before=None, after=None):
        self.respond(OBSERVE, edit("quantity[0]", "quantity"))
        self.exercise.side_effect = [before or measurements("$7\n"), after or measurements("$84\n")]
        self.assertEqual(self.invoke("--live")[1]["status"], "ready_for_review")
        self.complete.reset_mock()
        self.exercise.reset_mock()

    def test_replay_calls_no_provider_and_rechecks_existing_outputs(self):
        before = measurements("$7\n")
        before["suite"] = observation("", "Ran 1 test in 0.001s\n\nOK\n")
        after = {**before, "symptom": [observation("$84\n")] * 2}
        self.verified_run(before, after)
        retained = {path: path.read_bytes() for path in self.out.rglob("*") if path.is_file()}
        later_suite = observation("", "Ran 1 test in 0.019s\n\nOK\n")
        self.exercise.side_effect = [{**before, "suite": later_suite}, {**after, "suite": later_suite}]
        code, replay = self.invoke(mode="--replay")
        self.assertEqual((code, replay["status"], replay["calls"]), (0, "replay_passed", 0))
        self.assertEqual(self.exercise.call_count, 2)
        self.assertTrue(all(replay["checks"].values()))
        self.assertEqual(retained, {path: path.read_bytes() for path in self.out.rglob("*") if path.is_file()})
        self.complete.assert_not_called()

    def test_replay_rejects_live_mixed_mode_and_changed_brief(self):
        self.verified_run()
        self.assertEqual(self.invoke("--live", mode="--replay")[0], 1)
        self.brief.write_text(json.dumps({**BRIEF, "stdin": "13\n"}))
        self.assertEqual(self.invoke(mode="--replay")[1]["status"], "replay_provenance_mismatch")
        self.exercise.assert_not_called()
        self.complete.assert_not_called()

    def test_offline_replay_to_arena_requires_matching_task_and_empty_seat(self):
        self.verified_run()
        for label, task in (("wrong", "different"), ("same", BRIEF["task"])):
            plan, run = self.temp / (label + ".json"), self.temp / label
            plan.write_text(json.dumps({"task": task, "rubric": ["a", "b", "c"]}))
            arena.prepare(plan, run)
            self.exercise.side_effect = [measurements("$7\n"), measurements("$84\n")]
            code, result = self.invoke("--arena-run", str(run), mode="--replay")
            if label == "wrong":
                self.assertEqual(code, 1)
                self.assertFalse((run / "b/answer.txt").exists())
                continue
            self.assertEqual((code, result["arena_seat"]), (0, "B"))
            self.assertEqual((run / "b/answer.txt").read_bytes(), (self.out / "candidate.patch").read_bytes())
            self.exercise.side_effect = [measurements("$7\n"), measurements("$84\n")]
            self.assertEqual(self.invoke("--arena-run", str(run), mode="--replay")[0], 1)
            self.complete.assert_not_called()
            (run / "a/answer.txt").write_text("other patch")
            self.complete.side_effect = None
            self.complete.return_value = dict(model=engineer.MODEL, id="judge", content="ok", usage={})
            with patch("arena.api.key_source"):
                arena.dispatch(run, "judge")
            self.assertNotIn("response-2", self.complete.call_args.args[2])
            self.assertIn("other patch", self.complete.call_args.args[2])

    def test_replay_rejects_changed_test_evidence_and_patch(self):
        self.verified_run()
        patch_path = self.out / "candidate.patch"
        patch = patch_path.read_text()
        patch_path.write_text(patch + "\n")
        self.assertEqual(self.invoke(mode="--replay")[1]["status"], "replay_patch_mismatch")
        self.exercise.assert_not_called()
        patch_path.write_text(patch)
        self.exercise.side_effect = [measurements("$7\n"), measurements("$84\n", suite="changed\n")]
        code, result = self.invoke(mode="--replay")
        self.assertEqual((code, result["status"], result["observation"]), (1, "replay_evidence_mismatch", "after"))
        self.complete.assert_not_called()

    def test_replay_rejects_patch_that_changes_a_trusted_test_even_with_matching_hashes(self):
        self.verified_run()
        result = self.read("result.json")
        project = json.loads(MAP.read_text())
        files = engineer.snapshot(ROOT, result["commit"], project)
        changed = {**files, SMOKE: files[SMOKE].replace("28", "7")}
        patch = engineer.make_patch(files, changed, [SMOKE])
        (self.out / "candidate.patch").write_text(patch)
        (self.out / "result.json").write_text(json.dumps({
            **result, "patch_sha256": engineer.digest(patch), "patched_files": engineer.digests(changed)
        }))
        self.assertEqual(self.invoke(mode="--replay")[1]["status"], "replay_patch_mismatch")
        self.exercise.assert_not_called()
        self.complete.assert_not_called()


if __name__ == "__main__":
    unittest.main()
