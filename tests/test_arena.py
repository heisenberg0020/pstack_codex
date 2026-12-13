import json
import os
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

TASK = "Prepare a chronological analysis."
RUBRIC = ["rubric-specificity", "rubric-evidence", "rubric-readability"]
ANSWER_A = "第一行\n第二行\n"
ANSWER_B = "另一份结果"
VERDICT = "评审意见"


class ArenaTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fake_home = directory / "home"
        fake_home.mkdir()
        self.enterContext(patch.dict(os.environ, {"HOME": str(fake_home)}, clear=True))
        self.enterContext(redirect_stdout(StringIO()))
        self.enterContext(redirect_stderr(StringIO()))
        import arena

        self.main = arena.main
        responses = iter([("req1", ANSWER_B), ("req2", VERDICT)])

        def complete(model, system, user, max_tokens, /):
            request_id, content = next(responses)
            return dict(id=request_id, model=model, content=content, usage={})

        self.complete = self.enterContext(patch.object(arena.api, "complete", side_effect=complete))
        self.enterContext(patch.object(arena.api, "key_source", return_value="DEEPSEEK_API_KEY"))
        self.brief = directory / "brief.json"
        self.run_dir = directory / "run"
        self.candidate = ["candidate", "--run", str(self.run_dir)]
        self.judge = ["judge", "--run", str(self.run_dir)]
        self.answer_a = self.run_dir / "a/answer.txt"
        self.answer_b = self.run_dir / "b/answer.txt"

    def prepare(self, task=TASK, rubric=RUBRIC):
        self.brief.write_text(json.dumps({"task": task, "rubric": rubric}), encoding="utf-8")
        return self.main(["prepare", "--brief", str(self.brief), "--out", str(self.run_dir)])

    def assert_rejected(self, argv):
        calls = self.complete.call_count
        with self.assertRaises(SystemExit) as error:
            self.main(argv)
        self.assertNotIn(error.exception.code, (0, None))
        self.assertEqual(self.complete.call_count, calls)

    def test_run_sends_isolated_task_and_anonymous_judge_inputs_once(self):
        self.assertIn(self.prepare(), (None, 0))
        task_a = (self.run_dir / "a/task.txt").read_text(encoding="utf-8")
        task_b = (self.run_dir / "b/task.txt").read_text(encoding="utf-8")
        self.assertEqual(task_a, task_b)
        self.assertIn(TASK, task_a)
        for criterion in RUBRIC:
            self.assertNotIn(criterion, task_a)
        self.complete.assert_not_called()
        self.answer_a.write_text(ANSWER_A, encoding="utf-8")

        self.assertIn(self.main(self.candidate), (None, 0))
        model, system, user, _ = self.complete.call_args.args
        self.assertEqual(user, TASK)
        for private in (*RUBRIC, ANSWER_A.splitlines()[0]):
            self.assertNotIn(private, system + user)
        self.assertEqual(self.answer_b.read_text(encoding="utf-8"), ANSWER_B)
        self.assert_rejected(self.candidate)

        self.assertIn(self.main(self.judge), (None, 0))
        _, system, user, _ = self.complete.call_args.args
        for private in (model, "GPT", "req1", str(self.run_dir)):
            self.assertNotIn(private.casefold(), (system + user).casefold())
        payload = json.loads(user)
        self.assertEqual(set(payload), {"task", "rubric", "candidates"})
        self.assertEqual(payload["task"], TASK)
        self.assertEqual(payload["rubric"], RUBRIC)
        judge_dir = self.run_dir / "judge"
        mapping = json.loads((judge_dir / "mapping.json").read_text(encoding="utf-8"))
        self.assertEqual(set(mapping), {"X", "Y"})
        self.assertCountEqual(mapping.values(), ["A", "B"])
        texts = {"A": ANSWER_A, "B": ANSWER_B}
        self.assertEqual(payload["candidates"], {label: texts[side] for label, side in mapping.items()})
        self.assertEqual((judge_dir / "answer.txt").read_text(encoding="utf-8"), VERDICT)
        self.assert_rejected(self.judge)
        self.assertEqual(self.complete.call_count, 2)

    def test_judge_rejects_missing_blank_and_changed_candidates(self):
        self.prepare()
        self.answer_a.write_text(ANSWER_A, encoding="utf-8")
        self.assert_rejected(self.judge)
        self.answer_a.unlink()
        self.main(self.candidate)
        self.assert_rejected(self.judge)
        self.answer_a.write_text(" \n", encoding="utf-8")
        self.assert_rejected(self.judge)
        self.answer_a.write_text(ANSWER_A, encoding="utf-8")
        self.answer_b.write_text("被改写的候选B", encoding="utf-8")
        self.assert_rejected(self.judge)
        self.assertFalse((self.run_dir / "judge/answer.txt").exists())

    def test_partial_results_cannot_trigger_another_charge(self):
        self.prepare()
        for name in ("answer.txt", "receipt.json"):
            path = self.run_dir / "b" / name
            path.touch()
            self.assert_rejected(self.candidate)
            path.unlink()
        self.complete.assert_not_called()

    def test_rubric_validation_and_change_after_candidate_block_dispatch(self):
        self.prepare()
        plan_path = self.run_dir / "plan.json"
        plan = json.loads(plan_path.read_text())
        plan_path.write_text(json.dumps({**plan, "rubric": {"private": "details"}}))
        self.assert_rejected(self.candidate)
        plan_path.write_text(json.dumps(plan))
        self.main(self.candidate)
        self.answer_a.write_text(ANSWER_A)
        plan_path.write_text(json.dumps({**plan, "rubric": [*RUBRIC, "undisclosed"]}))
        self.assert_rejected(self.judge)
        self.complete.assert_called_once()

    def test_request_failure_cannot_be_retried_in_place(self):
        from arena_deepseek import DeepSeekError
        self.prepare()
        self.complete.side_effect = DeepSeekError("request timed out")
        with self.assertRaises(SystemExit):
            self.main(self.candidate)
        self.assert_rejected(self.candidate)
        self.complete.assert_called_once()

    def test_candidate_folder_redirect_is_rejected(self):
        self.prepare()
        folder = self.run_dir / "b"
        moved = self.run_dir / "redirect"
        folder.rename(moved)
        folder.symlink_to(moved, target_is_directory=True)
        self.assert_rejected(self.candidate)
        self.complete.assert_not_called()

    def test_prepare_rejects_blank_task_and_out_of_range_rubric(self):
        for task, rubric in [(" \n", RUBRIC), (TASK, RUBRIC[:2]), (TASK, [str(i) for i in range(7)])]:
            with self.subTest(task=task, rubric=rubric):
                with self.assertRaises(SystemExit) as error:
                    self.prepare(task, rubric)
                self.assertNotIn(error.exception.code, (0, None))
                self.assertFalse(self.run_dir.exists())
        self.complete.assert_not_called()
