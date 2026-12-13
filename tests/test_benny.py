"""Exercise the CLI with local reports and offline issue events."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
REPORT = json.loads((ROOT / "examples/feedback/conflict.json").read_bytes())


def issue(**overrides):
    fields = {k: v for k, v in REPORT.items() if k != "source"}
    return {
        "action": "opened",
        "repository": {"full_name": "sample/project"},
        "issue": {
            "number": 42,
            "state": "open",
            "html_url": "https://github.com/sample/project/issues/42",
            "body": "```json\n" + json.dumps(fields) + "\n```",
            **overrides,
        },
    }


class BennyTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "feedback"
        self.tool = ROOT / "tools/benny.py"

    def send(self, report, error=False, propose=False):
        path = self.root / "event.json"
        path.write_text(json.dumps(report), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "-I", "-B", str(self.tool), "--input", str(path), "--out", str(self.out)]
            + (["--propose"] if propose else []),
            text=True, capture_output=True, timeout=20,
        )
        if error:
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(json.loads(proc.stderr)["status"], "error")
            return
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_same_case_keeps_both_sources(self):
        first = self.send(REPORT)
        self.assertEqual(first["status"], "verified_existing_fix")
        evidence = self.out / first["evidence"]
        original = evidence.read_bytes()
        runs = json.loads(original)["runs"]
        self.assertEqual([r["exit"] for r in runs["v1"]["conflict"]], [1, 1])
        self.assertEqual([r["exit"] for r in runs["v2"]["conflict"]], [0, 0])
        self.assertIn("E,3,needs_review", runs["v2"]["conflict"][1]["stdout"])
        retry = self.send(issue())
        self.assertEqual(retry["status"], "duplicate")
        self.assertEqual(retry["original_status"], first["status"])
        self.assertEqual(retry["source"], "https://github.com/sample/project/issues/42")
        self.assertEqual(retry["original_source"], REPORT["source"])
        self.assertEqual(evidence.read_bytes(), original)
        self.assertEqual(len(list(self.out.glob("receipt-*.json"))), 2)

    def test_incomplete_unmapped_and_owned_never_start_replay(self):
        missing = self.send(issue(body="It crashed."))
        self.assertEqual(missing["status"], "needs_info")
        self.assertIn("version", missing["missing"])
        self.assertEqual(self.send(issue(body="9" * 5000))["status"], "needs_info")
        self.assertEqual(self.send(issue(body="[" * 2000))["status"], "needs_info")
        self.assertEqual(self.send(issue(assignees=[{"login": "dev"}]))["status"], "ignored")
        self.assertEqual(self.send({**REPORT, "owner": "dev"})["status"], "ignored")
        self.assertEqual(self.send({**REPORT, "version": "../v1.py"})["status"], "needs_review")
        self.assertEqual(self.send({**REPORT, "command": "echo hi"})["status"], "needs_review")
        self.send(issue(html_url="https://github.com/sample/project/issues/10"), error=True)
        self.assertFalse(list(self.out.glob("case-*.json")))

    def test_reported_version_must_itself_reproduce(self):
        self.assertEqual(self.send({**REPORT, "version": "v2"})["status"], "not_reproduced")

    def make_regression(self):
        self.tool = self.root / "tools/benny.py"
        self.tool.parent.mkdir()
        shutil.copyfile(ROOT / "tools/benny.py", self.tool)
        app = self.root / "experiments/prototype-feedback"
        app.mkdir(parents=True)
        shutil.copyfile(ROOT / "experiments/attempts.csv", app.parent / "attempts.csv")
        src = ROOT / "experiments/prototype-feedback"
        shutil.copyfile(src / "v1.py", app / "v1.py")
        shutil.copyfile(src / "v1.py", app / "v2.py")
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        return app, src

    def test_unfixed_then_malformed_then_fixed_in_same_outbox(self):
        app, src = self.make_regression()
        self.assertEqual(self.send(issue())["status"], "reproduced")
        (app / "v2.py").write_text("raise SystemExit(1)\n", encoding="utf-8")
        self.assertEqual(self.send(issue())["status"], "needs_review")
        shutil.copyfile(src / "v2.py", app / "v2.py")
        self.assertEqual(self.send(issue())["status"], "verified_existing_fix")
        self.assertEqual(len(list(self.out.glob("case-*.json"))), 3)

    def test_propose_only_verified_local_restoration(self):
        app, src = self.make_regression()
        missing = self.send(issue(), propose=True)
        self.assertEqual(missing["status"], "reproduced")
        self.assertNotIn("proposal", missing)
        self.out = self.root / "draft"
        subprocess.run(["git", "hash-object", "-w", str(src / "v2.py")],
                       cwd=self.root, check=True, capture_output=True)
        self.send(issue(assignees=[{"login": "dev"}]), propose=True)
        self.send(issue(labels=[{"name": "existing-fix"}]), propose=True)
        self.send({**REPORT, "existing_fix": "PR1"}, propose=True)
        self.assertFalse(list(self.out.glob("*.patch")))
        draft = self.send(issue(), propose=True)
        self.assertEqual(draft["status"], "reproduced")
        self.assertEqual((app / "v2.py").read_bytes(), (src / "v1.py").read_bytes())
        evidence = json.loads((self.out / draft["evidence"]).read_bytes())
        conflict = evidence["candidate"]["runs"]["conflict"]
        self.assertEqual([r["exit"] for r in conflict], [0, 0])
        subprocess.run(["git", "apply", str(self.out / draft["proposal"])],
                       cwd=self.root, check=True)
        self.assertEqual((app / "v2.py").read_bytes(), (src / "v2.py").read_bytes())
        self.assertEqual(self.send(issue(), propose=True)["status"], "verified_existing_fix")
        (app / "v2.py").write_bytes((src / "v1.py").read_bytes() + b"\n")
        changed = self.send(issue(), propose=True)
        self.assertEqual(changed["status"], "reproduced")
        self.assertNotIn("proposal", changed)

    def test_inconsistent_record_cannot_confirm_a_fix(self):
        record = self.out / self.send(REPORT)["evidence"]
        modified = json.loads(record.read_bytes())
        modified["runs"]["v2"]["conflict"][0]["stdout"] = ""
        record.write_text(json.dumps(modified), encoding="utf-8")
        self.send(REPORT, error=True)


if __name__ == "__main__":
    unittest.main()
