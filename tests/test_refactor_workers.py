"""Exercise worker handoffs and Arena replay offline, with real Git patch application."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import arena_engineer as engine
import arena_match as match
import benny_browser
import benny_project as project
import benny_reason as reason
import benny_watch as watch


class WorkerAnswers(unittest.TestCase):
    def answer(self, stage, raw):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        with self.assertRaises(reason.AwaitingAnswer):
            reason.reason(self.root, stage, {})

        def reply(command, **kwargs):
            Path(command[command.index("--output-last-message") + 1]).write_bytes(raw)

        with patch("subprocess.run", side_effect=reply):
            watch.worker(self.root / f"{stage}.request.json", self.root / f"{stage}.json")

    def test_ambiguous_or_contradictory_answer_never_published(self):
        for stage, raw in (
            ("review", b'{"decision":"reject","decision":"approve","evidence":"ok","risk":"low"}'),
            ("repair", b'{"decision":"repair","cause":"x","evidence":"y","edits":[]}'),
            ("repair", b'{"decision":"repair","cause":"x","evidence":"y","edits":'
                       b'[{"path":"a","path":"b","old":"x","new":"y"}]}'),
        ):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    self.answer(stage, raw)
                self.assertFalse((self.root / f"{stage}.json").exists())

    def test_valid_answer_survives_manual_readback(self):
        review = dict(decision="approve", evidence="已核对", risk="低")
        self.answer("review", json.dumps(review).encode())
        self.assertEqual(reason.reason(self.root, "review", {}), review)


def manifest(count):
    return dict(repository="demo/app", entry="app.py", editable=["app.py"],
                support=[f"x{i}.py" for i in range(count - 2)] + ["test.py"], tests=["test.py"])


class ProjectMaps(unittest.TestCase):
    def test_distinct_file_limits(self):
        for check, limit in ((project.check_map, 40), (engine.check_map, 512)):
            check(manifest(limit))
            with self.assertRaises(ValueError):
                check(manifest(limit + 1))

    def test_distant_ambiguous_names_and_invalid_paths(self):
        for first, last in (("a.py", "a.py"), ("a.py", "A.py"), ("각.py", "각.py"),
                            ("a.py", "../b.py"), ("a.py", "b" * 257)):
            config = manifest(90)
            config["support"][0], config["support"][-2] = first, last
            with self.subTest(last=last), self.assertRaises(ValueError):
                engine.check_map(config)

    def test_web_rules_see_whole_map_once(self):
        config = dict(manifest(512), driver="web", entry="index.html", editable=["index.html"],
                      observe="#result", tests=["test.json"])
        config["support"][-1] = "test.json"
        with patch.object(benny_browser, "validate_web", wraps=benny_browser.validate_web) as validate:
            engine.check_map(config)
        self.assertEqual(validate.call_count, 1)
        self.assertEqual(validate.call_args.args[0], config)


class PatchReplay(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = manifest(2)
        self.files = {"app.py": "wrong\n", "test.py": "smoke\n"}
        self.tests = [dict(task="fix", stdin=s, expected_stdout=s, control_stdin="0") for s in "123"]

    @staticmethod
    def observe(files, config, brief, media, **kwargs):
        result = engine.expected_observation(brief)
        if files["app.py"] == "wrong\n":
            result["stdout"] = "wrong"
        ok = dict(exit=0, stdout="", stderr="")
        return dict(symptom=[result] * 2, control=ok, suite=ok)

    def test_each_patch_once_but_fresh_measurements_for_each_case_and_seat(self):
        def observe(files, config, brief, media):
            if media.stem == "b" and brief["stdin"] == "2":
                raise RuntimeError("candidate failed on this case")
            result = self.observe(files, config, brief, media)
            if media.stem != "original":
                files["app.py"] = "wrong\n"
            return result

        answers = {k: project.make_patch(self.files, {**self.files, "app.py": k + "\n"}, ["app.py"])
                   for k in "ab"}
        out = self.root / "checks"
        with patch.object(engine, "measure", side_effect=observe) as measure, \
                patch.object(engine, "replay_patch", wraps=engine.replay_patch) as replay:
            result = match.evaluate(self.config, self.files, self.tests, answers, out, "base", "plan")
        self.assertEqual(measure.call_count, 9)
        self.assertEqual(result["eligible"], ["a"])
        self.assertEqual(result["checks"]["b"][1], {"patch_or_execution": False})
        self.assertTrue(all(result["checks"]["b"][2].values()))
        self.assertEqual(result["evidence"], match.evidence(out))
        self.assertEqual(replay.call_count, 2)

    def test_offline_replay_applies_once_and_still_checks_canonical_diff(self):
        script = self.root / "script.json"
        engine.write(script, [dict(action="read", paths=["app.py"]), dict(action="edit_and_test",
                              edits=[dict(path="app.py", old="wrong", new="fixed")])])
        out = self.root / "trial"
        args = SimpleNamespace(scripted=script, live=False, max_calls=2, out=out, replay=out, arena_run=None)
        self.enterContext(patch.object(engine, "load_inputs", return_value=(self.config, self.tests[0], out / "repo")))
        self.enterContext(patch.object(engine, "snapshot", return_value=self.files))
        self.enterContext(patch.object(engine, "git", return_value="base"))
        self.enterContext(patch.object(engine, "measure", side_effect=self.observe))
        result = engine.run(args)
        self.assertEqual(result["status"], "ready_for_review")
        args.scripted = None
        with patch("subprocess.run", wraps=subprocess.run) as apply:
            self.assertEqual(engine.replay(args)["status"], "replay_passed")
        modified = "comment\n" + (out / "candidate.patch").read_text()
        (out / "candidate.patch").write_text(modified)
        (out / "result.json").write_text(json.dumps(dict(result, patch_sha256=engine.digest(modified))))
        self.assertEqual(engine.replay(args)["status"], "replay_patch_mismatch")
        self.assertEqual(apply.call_count, 1)
