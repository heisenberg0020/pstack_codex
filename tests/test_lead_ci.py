"""Check exact-head PR observations without contacting GitHub."""
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from lead_ci import InspectionError, inspect_pr


REPO = "operator/example"
HEAD = "a1" * 20
OLD = "b2" * 20


def connection(nodes, cursor=None, total=None):
    return {"nodes": nodes, "totalCount": len(nodes) if total is None else total,
            "pageInfo": {"hasNextPage": cursor is not None, "endCursor": cursor}}


def check(identity, status="COMPLETED", conclusion="SUCCESS"):
    return {"__typename": "CheckRun", "id": identity, "status": status, "conclusion": conclusion}


def response(*, checks=None, threads=None, rollup_state="SUCCESS", commit=HEAD, repo=REPO, **facts):
    rollup = None
    if rollup_state is not None:
        rollup = {"state": rollup_state,
                  "contexts": connection([check("ci")]) if checks is None else checks}
    pr = {"number": 17, "state": "OPEN", "headRefOid": HEAD, "isDraft": False,
          "mergeStateStatus": "CLEAN", "mergeable": "MERGEABLE", "reviewDecision": None,
          "reviewThreads": connection([]) if threads is None else threads,
          "commits": {"nodes": [{"commit": {"oid": commit, "statusCheckRollup": rollup}}]}}
    pr.update(facts)
    data = {"data": {"repository": {"nameWithOwner": repo, "pullRequest": pr}}}
    return subprocess.CompletedProcess([], 0, json.dumps(data), "")


class LeadCITests(unittest.TestCase):
    def setUp(self):
        self.gh = self.enterContext(patch("lead_ci.subprocess.run"))

    def inspect(self):
        return inspect_pr(REPO, 17, HEAD)

    def test_explicit_read_query_and_compact_evidence(self):
        self.gh.return_value = response(checks=connection([
            check("private-check-id"), check("skipped-id", conclusion="SKIPPED"),
            {"__typename": "StatusContext", "id": "private-status-id", "state": "SUCCESS"},
        ]), threads=connection([{"id": "private-thread-id", "isResolved": True}]))
        self.assertEqual(inspect_pr(REPO.upper(), 17, HEAD.upper()), {
            "state": "passed", "reason": "checks_passed", "head": HEAD, "checks": 3,
            "failed_checks": 0, "passed_checks": 2, "pending_checks": 0, "skipped_checks": 1,
            "unresolved_threads": 0,
        })
        command = self.gh.call_args.args[0]
        self.assertEqual(command[:7], ["gh", "api", "--hostname", "github.com", "--method", "POST", "graphql"])
        self.assertIn("owner=OPERATOR", command)
        self.assertIn("repo=EXAMPLE", command)
        self.assertIn("number=17", command)
        query = next(arg for arg in command if arg.startswith("query="))
        self.assertTrue(query.removeprefix("query=").strip().startswith("query LeadCI("))
        self.assertNotIn("mutation", query)
        self.assertNotIn("comments", query)

    def test_invalid_coordinates_are_rejected_before_gh(self):
        for args in [("-o/r", 17, HEAD), ("https://github.com/o/r", 17, HEAD),
                     ("o/..", 17, HEAD), (REPO, True, HEAD), (REPO, 0, HEAD),
                     (REPO, 2**31, HEAD), (REPO, "17", HEAD), (REPO, 17, HEAD[:7]),
                     (REPO, 17, "g" * 40)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                inspect_pr(*args)
        self.gh.assert_not_called()

    def test_head_and_commit_lock(self):
        for page, head, reason in [
            (response(headRefOid=OLD, state="MERGED"), OLD, "head_changed"),
            (response(commit=OLD), HEAD, "check_commit_mismatch"),
            (response(headRefOid=None), None, "head_unavailable"),
            (response(commits={"nodes": []}), HEAD, "head_commit_unavailable"),
        ]:
            with self.subTest(reason=reason):
                self.gh.return_value = page
                result = self.inspect()
                self.assertEqual((result["state"], result["head"], result["reason"]), ("blocked", head, reason))

    def test_open_pr_gates_and_terminal_states(self):
        for page, state, reason in [
            (response(rollup_state=None), "pending", "checks_missing"),
            (response(checks=connection([])), "pending", "checks_missing"),
            (response(checks=connection([check("ci", "IN_PROGRESS", None)])), "pending", "checks_pending"),
            (response(rollup_state="PENDING"), "pending", "checks_pending"),
            (response(checks=connection([check("ci", conclusion="CANCELLED")])), "failed", "checks_failed"),
            (response(rollup_state="ERROR"), "failed", "checks_failed"),
            (response(reviewDecision="CHANGES_REQUESTED"), "review_required", "changes_requested"),
            (response(reviewDecision="REVIEW_REQUIRED"), "review_required", "review_required"),
            (response(mergeStateStatus="BLOCKED"), "blocked", "github_merge_gate"),
            (response(mergeStateStatus="BEHIND"), "blocked", "github_merge_gate"),
            (response(mergeable="UNKNOWN"), "pending", "mergeability_unknown"),
            (response(mergeable="CONFLICTING"), "blocked", "merge_conflicts"),
            (response(isDraft=True), "blocked", "draft_pr"),
            (response(state="CLOSED"), "closed", "pr_closed"),
            (response(state="MERGED"), "merged", "pr_merged"),
        ]:
            with self.subTest(state=state, reason=reason):
                self.gh.return_value = page
                result = self.inspect()
                self.assertEqual((result["state"], result["reason"]), (state, reason))

    def test_later_pages_include_both_review_and_ci(self):
        self.gh.side_effect = [
            response(threads=connection([{"id": "thread1", "isResolved": True}], "threads-1", 2),
                     checks=connection([check("check1")], "checks-1", 3)),
            response(threads=connection([{"id": "thread2", "isResolved": False}], total=2),
                     checks=connection([check("check2")], "checks-2", 3)),
            response(checks=connection([check("check3", conclusion="FAILURE")], total=3)),
        ]
        result = self.inspect()
        self.assertEqual((result["state"], result["reason"]), ("review_required", "unresolved_threads"))
        self.assertEqual((result["checks"], result["failed_checks"], result["unresolved_threads"]), (3, 1, 1))
        second, third = (call.args[0] for call in self.gh.call_args_list[1:])
        self.assertIn("threadsAfter=threads-1", second)
        self.assertIn("checksAfter=checks-1", second)
        self.assertIn("threads=false", third)
        self.assertIn("checksAfter=checks-2", third)

    def test_draft_inspection_is_opt_in_and_never_claims_merge_readiness(self):
        for facts in ({"isDraft": True}, {"mergeStateStatus": "DRAFT"}):
            with self.subTest(facts=facts):
                self.gh.return_value = response(**facts)
                self.assertEqual(self.inspect()["reason"], "draft_pr")
                inspected = inspect_pr(REPO, 17, HEAD, inspect_draft=True)
                self.assertEqual((inspected["state"], inspected["passed_checks"]), ("draft_green", 1))

    def test_draft_inspection_honors_identity_review_and_failed_checks(self):
        for facts, expected in [
            (dict(headRefOid=OLD), "blocked"), (dict(commit=OLD), "blocked"),
            (dict(mergeable="CONFLICTING"), "blocked"),
            (dict(threads=connection([{"id": "t", "isResolved": False}])), "review_required"),
            (dict(rollup_state="FAILURE"), "failed"), (dict(rollup_state="PENDING"), "pending"),
            (dict(checks=connection([])), "pending"),
            (dict(checks=connection([check("x", conclusion="SKIPPED")])), "blocked"),
        ]:
            with self.subTest(facts=facts):
                self.gh.return_value = response(isDraft=True, **facts)
                self.assertEqual(inspect_pr(REPO, 17, HEAD, inspect_draft=True)["state"], expected)

    def test_draft_flag_changed_during_pagination_invalidates_snapshot(self):
        self.gh.side_effect = [
            response(isDraft=True, checks=connection([check("one")], "next", 2)),
            response(isDraft=False, checks=connection([check("two")], total=2)),
        ]
        result = inspect_pr(REPO, 17, HEAD, inspect_draft=True)
        self.assertEqual((result["state"], result["reason"]), ("pending", "snapshot_changed"))

    def test_pr_changes_during_pagination(self):
        first = response(checks=connection([check("ci")], "checks-1", 2))
        for page, state, reason in [
            (response(headRefOid=OLD, commit=OLD), "blocked", "head_changed"),
            (response(state="CLOSED"), "closed", "pr_closed"),
            (response(reviewDecision="REVIEW_REQUIRED"), "pending", "snapshot_changed"),
        ]:
            with self.subTest(reason=reason):
                self.gh.side_effect = [first, page]
                result = self.inspect()
                self.assertEqual((result["state"], result["reason"], result["checks"]), (state, reason, None))

    def test_consecutive_queries_use_fresh_checks(self):
        self.gh.side_effect = [response(rollup_state="PENDING"), response()]
        self.assertEqual(self.inspect()["state"], "pending")
        self.assertEqual(self.inspect()["state"], "passed")

    def test_action_required_is_not_a_code_failure_and_is_rechecked(self):
        gate = check("fork-ci", conclusion="ACTION_REQUIRED")
        self.gh.side_effect = [
            response(checks=connection([gate]), rollup_state="FAILURE"),
            response(checks=connection([gate, check("unit", conclusion="FAILURE")]), rollup_state="ERROR"),
            response(checks=connection([gate]), reviewDecision="CHANGES_REQUESTED"),
            response(checks=connection([check("fork-ci")])),
        ]
        waiting = self.inspect()
        self.assertEqual((waiting["state"], waiting["reason"]), ("pending", "action_required"))
        self.assertEqual((waiting["pending_checks"], waiting["failed_checks"]), (1, 0))
        failed = self.inspect()
        self.assertEqual((failed["state"], failed["failed_checks"]), ("failed", 1))
        review = self.inspect()
        self.assertEqual((review["state"], review["checks_passed"]), ("review_required", False))
        self.assertEqual(self.inspect()["state"], "passed")

    def test_workflow_waits_even_without_check_runs_and_does_not_grant_success(self):
        def observed(conclusion, page, **facts):
            run = dict(id=71, head_sha=HEAD, repository={"full_name": REPO}, status="completed",
                       conclusion=conclusion)
            run.update(facts)
            self.gh.side_effect = [page, subprocess.CompletedProcess([], 0, json.dumps(run), "")]
            return inspect_pr(REPO, 17, HEAD, run_id=71)

        waiting = observed("action_required", response(rollup_state=None))
        self.assertEqual((waiting["state"], waiting["reason"], waiting["checks"]),
                         ("pending", "action_required", 0))
        self.assertIn("repos/operator/example/actions/runs/71", self.gh.call_args.args[0])
        self.assertEqual(observed("success", response(rollup_state=None))["reason"], "checks_missing")
        self.assertEqual(observed("success", response())["state"], "passed")
        self.assertEqual(observed("failure", response())["state"], "failed")
        self.assertEqual(observed(None, response(), status="queued")["state"], "pending")
        for mismatch in (dict(head_sha=OLD), dict(id=72), dict(repository={"full_name": "other/repo"})):
            with self.subTest(mismatch=mismatch), self.assertRaises(InspectionError):
                observed("success", response(), **mismatch)

    def test_no_success_or_no_successful_rollup_cannot_pass(self):
        self.gh.return_value = response(checks=connection([
            check("skipped", conclusion="SKIPPED"), check("neutral", conclusion="NEUTRAL"),
        ]))
        result = self.inspect()
        self.assertEqual((result["state"], result["reason"], result["passed_checks"]),
                         ("blocked", "checks_success_unverified", 0))
        self.gh.return_value = response(rollup_state="PENDING")
        result = self.inspect()
        self.assertEqual((result["state"], result["reason"], result["passed_checks"]),
                         ("pending", "checks_pending", 1))

    def test_changes_requested_takes_precedence_over_ci_failure(self):
        self.gh.return_value = response(reviewDecision="CHANGES_REQUESTED", rollup_state="FAILURE",
                                        checks=connection([check("failed", conclusion="FAILURE")]))
        result = self.inspect()
        self.assertEqual((result["state"], result["reason"], result["failed_checks"]),
                         ("review_required", "changes_requested", 1))

    def test_incomplete_malformed_or_failed_queries_are_closed(self):
        malformed = subprocess.CompletedProcess([], 0, "secret invalid JSON", "secret")
        errors = subprocess.CompletedProcess([], 0, '{"data": {}, "errors": [{"message":"secret"}]}', "")
        oversized = response(checks=connection([check("ci")], total=2))
        repeated = [response(checks=connection([check("ci")], "cursor", 2)),
                    response(checks=connection([check("ci")], total=2))]
        timeout = subprocess.TimeoutExpired(["secret"], 15, stderr="secret")
        for pages in [[malformed], [errors], [timeout], [oversized], repeated,
                      [response(repo="other/repo")], [response(number=18)],
                      [response(checks=connection([check("ci", conclusion="UNKNOWN")]))],
                      [response(threads=connection([{"id": "t1", "isResolved": "true"}]))]]:
            with self.subTest(pages=len(pages)):
                self.gh.side_effect = pages
                with self.assertRaises(InspectionError) as error:
                    self.inspect()
                self.assertNotIn("secret", str(error.exception))


if __name__ == "__main__":
    unittest.main()
