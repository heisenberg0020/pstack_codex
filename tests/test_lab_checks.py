"""Exercise the normal model loop against isolated CLI and browser fixtures without an API."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_engineering_lab import EXAMPLES, fixture, lab


TERMINAL = {"batch": {"argv": ["batch.py", "--sum", "12,3"], "diagnostic": True}}
BROWSER = {"compute": {"entry": "server.py",
                       "steps": [{"op": "click", "selector": "button"},
                                 {"op": "text", "selector": "button", "value": "Sum 15"}]}}
BATCH = """import sys
from calc import total
assert sys.argv[1:] == ['--sum', '12,3']
value = total(sys.argv[2])
print("batch", value)
sys.exit(int(value != 15))
"""


class LabChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.repo = fixture(self.tmp, "python")
        self.out = self.tmp / "evidence"
        self.request = self.tmp / "input.json"
        self.spec = lab.spec_from(EXAMPLES / "python.json")
        self.spec["files"].extend(["batch.py", "server.py"])
        self.steps = json.loads((EXAMPLES / "python-actions.json").read_text())[1:]
        (self.repo / "batch.py").write_text(BATCH)
        self.commit()

    def commit(self):
        for args in (["add", "."], ["-c", "user.name=Test", "-c", "user.email=test@example.org",
                                    "-c", "commit.gpgsign=false", "commit", "-qm", "Fixture"]):
            subprocess.run(["git", "-C", self.repo, *args], check=True,
                           env=dict(PATH=os.environ["PATH"], HOME=str(self.tmp), GIT_CONFIG_NOSYSTEM="1"))

    def run_lab(self, *options):
        self.request.write_text(json.dumps(self.spec))
        args = ["--repo", self.repo, "--input", self.request, *options]
        return lab.run(lab.options(list(map(str, args))))

    def scripted(self, steps):
        script = self.tmp / "actions.json"
        script.write_text(json.dumps(steps))
        return self.run_lab("--out", self.out, "--scripted", script)

    def test_operator_allowlist(self):
        for argv in (["/bin/sh", "main.py"], ["../other.py"], ["calc.py"], ["unknown.py"],
                     ["batch.py", "a\nb"], ["-c", "print(0)"]):
            with self.subTest(argv=argv), self.assertRaises(ValueError):
                self.spec["terminal"] = {"batch": {"argv": argv}}
                self.run_lab("--out", self.out)
        self.spec.pop("terminal")
        for first in ({"op": "goto", "selector": "button", "url": "https://outside.invalid"},
                      {"op": "click", "selector": "body >> span"},
                      {"op": "fill", "selector": "#userid", "value": "A" * 513}):
            with self.subTest(first=first), self.assertRaises(ValueError):
                self.spec["browser"] = {"compute": dict(entry="server.py",
                                                        steps=[first, BROWSER["compute"]["steps"][-1]])}
                self.run_lab("--out", self.out)
        self.assertFalse(self.out.exists())

    def test_model_cannot_supply_program_or_journey(self):
        for tool, extra in (("terminal", {"argv": ["batch.py"]}), ("terminal", {"stdin": "override"}),
                            ("browser", {"steps": []}), ("browser", {"paths": ["/"]})):
            with self.subTest(tool=tool), self.assertRaises(ValueError):
                lab.actions({"action": tool, "query": "batch", **extra})
        with patch.object(lab, "measure", return_value={"build": {"exit": 1}}):
            result = self.scripted([{"action": "terminal", "query": "/bin/sh"},
                                    {"action": "browser", "query": "http://127.0.0.1"}])
        self.assertEqual(result["status"], "budget_exhausted")
        for n in (1, 2):
            self.assertEqual(json.loads((self.out / f"round-0{n}/result.json").read_text())["status"], "rejected")

    def test_diagnostic_is_opt_in_and_sensitive_output_withheld(self):
        for diagnostic, text, expected in [(False, "private output", None),
                                           (True, "password='not-for-egress'", "withheld"),
                                           (True, "a"*501, "a"*400)]:
            with self.subTest(diagnostic=diagnostic, expected=expected):
                self.spec["terminal"] = {"batch": {"argv": ["batch.py"], "diagnostic": diagnostic}}
                self.out = self.tmp / str(len(text))
                with patch.object(lab, "measure", return_value={"build": {"exit": 1}}), patch.object(
                        lab.checks, "invoke", return_value=dict(exit=0, stdout=text, stderr="")):
                    report = self.scripted([{"action": "terminal", "query": "batch"}])
                self.assertEqual(report["checks"][0]["result"].get("diagnostic"), expected)

    def test_terminal_gate_on_green_cli(self):
        self.spec.update(terminal=TERMINAL, examples=self.spec["examples"][1:])
        try:
            result = self.scripted(self.steps)
        except RuntimeError as exc:
            if "sandbox unavailable" in str(exc) or "requires bubblewrap" in str(exc):
                self.skipTest(str(exc))
            raise
        self.assertEqual(result["status"], "ready_for_review")
        self.assertEqual([r["result"]["exit"] for r in result["checks"]], [1, 0])
        self.assertEqual(self.run_lab("--replay", self.out)["status"], "replay_passed")
        (self.out / "terminal-batch/command.json").write_text("{}")
        with self.assertRaises(ValueError):
            self.run_lab("--replay", self.out)

    @unittest.skipUnless(os.getenv("LAB_BROWSER") == "1" and sys.platform == "darwin",
                         "Needs macOS, Playwright, Chromium and recording tools")
    def test_model_driven_repair_and_replay(self):
        self.spec.update(terminal=TERMINAL, browser=BROWSER)
        packets = []

        def answer(model, prompt, raw, budget):
            self.assertEqual(budget, 4096)
            self.assertNotIn("--sum", raw)
            self.assertNotIn("Sum 15", raw)
            self.assertNotIn("server.log", raw)
            packet = json.loads(raw)
            packets.append(packet)
            if len(packets) == 1:
                self.assertEqual(packet["project"]["checks"], {"terminal": ["batch"], "browser": ["compute"]})
                action = dict(action="terminal", query="batch")
            elif len(packets) == 2:
                self.assertEqual(packet["previous"]["diagnostic"], "batch 12")
                action = dict(action="browser", query="compute")
            elif len(packets) == 3:
                self.assertEqual(packet["previous"],
                                 dict(tool="browser", name="compute", exit=1, reason="step_failed", step=2))
                action = self.steps[0]
            else:
                self.assertEqual([r["exit"] for r in packet["recent_checks"]], [1, 1])
                action = self.steps[1]
            return dict(model=model, content=json.dumps(action), id=f"offline-{len(packets)}")

        with patch.object(lab.api, "complete", side_effect=answer):
            result = self.run_lab("--out", self.out, "--live", "--max-calls", 4)
            self.assertEqual(result["status"], "ready_for_review")
            self.assertEqual([r["result"]["exit"] for r in result["checks"]], [1, 1, 0, 0])
            for turn in ("round-02", "round-04"):
                media = self.out / turn / "browser-compute"
                self.assertGreater((media / "screenshot.png").stat().st_size, 128)
                self.assertGreater((media / "video.webm").stat().st_size, 128)
            self.assertEqual(self.run_lab("--replay", self.out)["status"], "replay_passed")
            self.assertEqual(len(packets), 4)
            self.assertFalse(lab.git(self.repo, "status", "--porcelain"))
            with (self.out / "round-04/browser-compute/video.webm").open("ab") as f:
                f.write(b"tampered")
            with self.assertRaisesRegex(ValueError, "Replay"):
                self.run_lab("--replay", self.out)


if __name__ == "__main__":
    unittest.main()
