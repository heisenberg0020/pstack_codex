"""New commitments and late changes must reach the same acceptance decision."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import test_acceptance
import acceptance
import engineering_lead
import product_review


class Follow(unittest.TestCase):
    setUp = test_acceptance.Acceptance.setUp
    git = test_acceptance.Acceptance.git
    commit = test_acceptance.Acceptance.commit
    save = test_acceptance.Acceptance.save
    verify = test_acceptance.Acceptance.verify

    def test_advice_and_drafts_keep_online_result_bound_to_the_same_run(self):
        memory = self.root / "decisions.sqlite"
        self.spec["online"] = ["pause"]
        self.save()
        first = self.verify(memory=memory)
        product_review.record(self.repo, memory, dict(key="tone", kind="preference", source="user",
                              summary="Muted colors", applies_to=["reader"]), confirmed=True)
        product_review.record(self.repo, memory, dict(key="idea", kind="maintainer", source="review",
                              summary="Consider a second view", requirements=["panel"]))
        view = acceptance.preview(self.repo, self.base, self.config, memory)
        self.assertEqual(["tone"], [x["key"] for x in view["lessons"]])
        self.assertEqual(["idea"], [x["key"] for x in view["drafts"]])
        result = self.verify(memory=memory, online=dict(proof=first["proof"], results={"pause": "passed"}))
        self.assertEqual(("passed", first["evidence"], False),
                         (result["status"], result["evidence"], result["approved"]))

    def test_only_applicable_decisions_invalidate_evidence(self):
        memory = self.root / "decisions.sqlite"
        event = dict(key="nav", kind="user", source="user", summary="Keep history", applies_to=["keep"])
        first = self.verify(memory=memory)
        product_review.record(self.repo, memory, event, confirmed=True)
        self.assertEqual(first, self.verify(memory=memory, reuse=True))
        event["applies_to"] = ["other", "reader"]
        product_review.record(self.repo, memory, event, confirmed=True)
        self.assertEqual("stale", self.verify(memory=memory, reuse=True)["status"])
        second = self.verify(memory=memory)
        event["summary"] = "Keep the current page"
        product_review.record(self.repo, memory, event)
        self.assertEqual(second, self.verify(memory=memory, reuse=True))
        product_review.record(self.repo, memory, event, confirmed=True)
        self.assertEqual("stale", self.verify(memory=memory, reuse=True)["status"])
        product_review.withdraw(self.repo, memory, "nav")
        self.assertEqual("stale", self.verify(memory=memory, reuse=True)["status"])

    def test_reordering_shared_commands_invalidates_old_proof(self):
        initial = self.verify()
        self.assertEqual("passed", initial["status"])
        self.spec["checks"] = dict(reversed(self.spec["checks"].items()))
        self.save()
        self.assertEqual("stale", self.verify(reuse=True)["status"])

    def test_moving_base_during_evidence_read_cannot_pass(self):
        self.assertEqual("passed", self.verify()["status"])
        original = acceptance.desktop.tree
        def moved(path, **kwargs):
            tree = original(path, **kwargs)
            self.git("update-ref", "refs/heads/main", self.head)
            return tree
        with patch.object(acceptance.desktop, "tree", moved):
            self.assertEqual("stale", self.verify(reuse=True)["status"])

    def test_reuse_checks_artifacts_and_memory(self):
        memory = self.root / "memory.sqlite"
        first = self.verify(memory=memory)
        self.assertEqual("passed", first["status"])
        (self.out / first["evidence"] / "candidate-reader.log").write_text("changed")
        self.assertEqual("stale", self.verify(memory=memory, reuse=True)["status"])
        self.assertEqual("passed", self.verify(memory=memory)["status"])
        product_review.record(self.repo, memory, dict(key="menu", kind="maintainer", source="user_relay",
                              summary="Retain history", requirements=["history"]), confirmed=True)
        self.assertEqual("stale", self.verify(memory=memory, reuse=True)["status"])
        self.assertEqual(["history"], self.verify(memory=memory)["missing"])

    def test_reuses_only_unchanged_runs_and_catches_a_late_regression(self):
        def update():
            (self.repo / "reader.py").write_text("def visit(): return -1\n")
            self.commit()
        def clock(_):
            if len(results) == 2:
                update()
        results = []
        for value in acceptance.watch(self.repo, "refs/heads/main", "refs/heads/topic",
                                      self.config, self.out, cycles=3, interval=30, wait=clock):
            results.append(value)
        self.assertEqual(["passed", "passed", "failed"], [r["status"] for r in results])
        self.assertEqual(results[0]["proof"], results[1]["proof"])
        self.assertNotEqual(results[1]["proof"], results[2]["proof"])
        self.assertEqual("regressed", results[-1]["checks"]["keep"])

    def test_watch_does_not_execute_edited_check_definitions(self):
        def edit(_):
            self.spec["checks"]["reader"] = [sys.executable, "-c", "print('edited')"]
            self.save()
        results = list(acceptance.watch(self.repo, "refs/heads/main", "refs/heads/topic",
                                        self.config, self.out, cycles=2, interval=30, wait=edit))
        self.assertEqual(["passed", "stale"], [r["status"] for r in results])
        self.assertEqual(1, len(list(self.out.glob("run-*"))))

    def test_fork_report_cannot_override_local_object_identity(self):
        report = self.root / "fork.json"
        obj = dict(target=dict(base=self.base, head=self.head), merge=dict(tree=self.git("rev-parse", "HEAD^{tree}")))
        report.write_text(json.dumps(obj))
        self.assertEqual("passed", self.verify(fork=report)["status"])
        obj["target"]["head"] = self.base
        report.write_text(json.dumps(obj))
        self.assertEqual("stale", self.verify(fork=report, reuse=True)["status"])
        self.assertEqual("fork_moved", self.verify(fork=report)["status"])

    def test_queue_state_matches_summary_when_base_moves(self):
        plan = self.root / "plan.json"
        plan.write_text(json.dumps(dict(tasks=[dict(id="test", kind="acceptance", head=self.head,
                        repo="demo", map=self.config.name, base="refs/heads/main")])))
        args = engineering_lead.parse(["--plan", str(plan), "--out", str(self.out)])
        self.assertEqual("passed", engineering_lead.run(args)["status"])
        self.git("update-ref", "refs/heads/main", self.head)
        self.assertEqual("needs_attention", engineering_lead.run(args)["status"])
        for file in ("state.json", "summary.json"):
            self.assertEqual("stale", json.loads((self.out / file).read_text())["test"]["status"])


if __name__ == "__main__":
    unittest.main()
