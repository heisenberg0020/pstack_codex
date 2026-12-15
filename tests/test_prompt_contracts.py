import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import benny_feedback as feedback
import benny_reason as worker
import lead_feature


class WorkerContracts(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def reply(self, stage, raw, project=None):
        with self.assertRaises(worker.AwaitingAnswer):
            worker.reason(self.folder, stage, {"project": project or {}})
        (self.folder / (stage + ".json")).write_text(raw)
        return worker.reason(self.folder, stage, {"project": project or {}})

    def test_ambiguous_verdict(self):
        raw = '{"decision":"reject","decision":"approve","evidence":"ok","risk":"low"}'
        with self.assertRaises(ValueError):
            self.reply("review", raw)

    def test_no_edits_with_ownership_gate(self):
        result = dict(decision="owned", cause="", evidence="", edits=[dict(path="x", old="a", new="b")])
        with self.assertRaises(ValueError):
            self.reply("repair", json.dumps(result))

    def test_no_false_signal_for_slowdown(self):
        result = dict(kind="performance", gate="open", area="loop", reason="slow", stdin="5",
                      control_stdin="1", expected_stdout="2", wrong_signal="crash")
        with self.assertRaises(ValueError):
            self.reply("triage", json.dumps(result), {"performance": {}})

    def test_decline_has_no_edits(self):
        args = SimpleNamespace(out=self.folder, codex=False, replay=False)
        with self.assertRaises(worker.AwaitingAnswer):
            lead_feature.answer(args, "proposal", {})
        proposal = dict(decision="decline", rationale="unclear", edits=[dict(path="x", old="a", new="b")])
        (self.folder / "proposal.json").write_text(json.dumps(proposal))
        with self.assertRaises(ValueError):
            lead_feature.answer(args, "proposal", {})

    def test_duplicate_semantic_match(self):
        data = dict(report=dict(text="broken", source="new"))
        history = [(dict(source="old"), "broken")]
        answer = dict(matches=[dict(candidate="0", reason="same symptoms")] * 2)
        with patch.object(feedback, "history", return_value=history), patch.object(
                feedback.media, "ask", return_value=answer), self.assertRaises(ValueError):
            feedback.similar(SimpleNamespace(semantic=True), data, self.folder)

    def test_single_action(self):
        import engineering_lab as lab
        for value in [dict(action="stop", query="also search"), dict(action="read", paths=["x", "x"]),
                      dict(action="terminal"), dict(action="edit_and_test", edits=[]),
                      dict(action="test", edits=[dict(path="x", old="a", new="b")])]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                lab.actions(value)

    def test_prompt_examples_and_full_output_share_contract(self):
        import engineering_lab as lab
        lines = [json.loads(line) for line in lab.PROMPT.splitlines() if line.startswith("{")]
        self.assertEqual([v["action"] for v in lines], lab.SCHEMA["properties"]["action"]["enum"])
        for value in lines:
            normalized = lab.actions(value)
            self.assertEqual(normalized, lab.actions(normalized))
        self.assertEqual("", lab.actions(dict(action="probe", stdin=""))["stdin"])


if __name__ == "__main__":
    unittest.main()
