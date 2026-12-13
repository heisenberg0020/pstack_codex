"""Offline review and CI selection with synthetic REST, GraphQL and job logs."""
from hashlib import sha256
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import lead_campaign as campaign
import lead_feedback as feedback
import lead_fix as fix

REPO, HEAD = "example/app", "a" * 40
PROJECT = dict(editable=["app.py"], support=["test_app.py"])
TARGET = dict(repository=REPO, pr=17, head=HEAD, check="unit", project=PROJECT,
              reviewers=["lee", "pat"], ci_diagnostics=True)


def review(number, body="", state="COMMENTED", user="Lee", sha=HEAD):
    return dict(id=number, node_id=f"R{number}", user={"login": user}, body=body,
                state=state, commit_id=sha)


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.api = self.enterContext(patch.object(fix, "github"))
        self.graphql = self.enterContext(patch.object(campaign.lead_ci, "_graphql"))
        self.comment = dict(id="C", body="Please handle zero.", author={"login": "lee"},
                            commit={"oid": HEAD}, originalCommit={"oid": HEAD},
                            pullRequestReview={"id": "R1"})
        self.thread = dict(id="T", isResolved=False, isOutdated=False, path="app.py",
                           line=8, diffSide="RIGHT", comments=dict(totalCount=1, nodes=[self.comment]))

    def read(self, items, threads=()):
        self.api.return_value = items
        pr = dict(number=17, state="OPEN", headRefOid=HEAD,
                  reviewThreads=dict(totalCount=len(threads), nodes=list(threads)))
        self.graphql.return_value = dict(data=dict(repository=dict(nameWithOwner=REPO, pullRequest=pr)))
        return campaign.review(TARGET, dict(unresolved_threads=len(threads)))

    def test_ordinary_review_requires_current_authorized_reviewer(self):
        ignored = [review(1, "other", user="Sam"), review(2, "old", sha="b" * 40)]
        self.assertIsNone(self.read(ignored))
        self.assertEqual(self.read([*ignored, review(3, " Handle zero. ")]),
                         dict(report="Handle zero.", reviews=[dict(review=3, author="lee", state="COMMENTED")]))
        self.graphql.assert_not_called()

    def test_approval_retires_only_earlier_feedback_by_same_author_on_same_head(self):
        first = review(1, "old")
        approved = review(2, state="APPROVED", user="LEE")
        self.assertIsNone(self.read([first, approved]))
        self.assertEqual(self.read([first, approved, review(3, "new")])["report"], "new")
        self.assertEqual(self.read([first, dict(approved, commit_id="b" * 40)])["report"], "old")
        self.assertEqual(self.read([first, review(2, state="APPROVED", user="Pat")])["report"], "old")

    def test_authorized_inline_keeps_location_but_open_thread_blocks_after_approval(self):
        first = review(1, "Calculation")
        result = self.read([first], [self.thread])
        self.assertEqual(result["report"], "Calculation\n\nPlease handle zero.\n\napp.py:8")
        self.assertEqual(result["reviews"][0]["inline"], dict(thread="T", comment="C", path="app.py", line=8))
        stop = self.read([first, review(2, state="APPROVED")], [self.thread])
        self.assertEqual(stop["status"], "review_required")
        self.assertNotIn("report", stop)

    def test_unverified_inline_and_conflicting_requests_require_review(self):
        for change in (dict(author={"login": "Pat"}), dict(originalCommit={"oid": "b" * 40}),
                       dict(pullRequestReview={"id": "other"})):
            with self.subTest(change=change), patch.dict(self.comment, change):
                self.assertEqual(self.read([review(1)], [self.thread])["reason"], "unverified_inline_review")
        result = self.read([review(1, "Round up"), review(2, "Round down", user="Pat")])
        self.assertEqual(result["reason"], "competing_reviews")
        self.assertNotIn("report", result)
        self.assertEqual(self.read([review(1, "Wait", "CHANGES_REQUESTED", "Sam")])["reason"],
                         "unaddressed_objection")


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.api = self.enterContext(patch.object(fix, "github"))
        self.log = self.enterContext(patch.object(feedback, "job_log"))
        self.check = dict(id=13, name="unit", app={"slug": "github-actions"}, head_sha=HEAD,
                          conclusion="failure", status="completed",
                          details_url=f"https://github.com/{REPO}/actions/runs/42/job/61")
        self.job = dict(id=61, run_id=42, head_sha=HEAD, status="completed", conclusion="failure",
                        check_run_url=f"https://api.github.com/repos/{REPO}/check-runs/13")
        self.note = dict(annotation_level="failure", path="app.py", message="Expected 7")

    def read(self, notes, target=TARGET):
        self.check["output"] = {"annotations_count": len(notes)}
        self.api.side_effect = [dict(total_count=1, check_runs=[self.check]), notes, self.job]
        return fix.annotation(target, PROJECT["editable"])

    def test_sensitive_annotations_block_both_paths_without_log_fallback(self):
        for title, enabled in (("Poteto regression", True), ("Poteto regression", False), ("ordinary", True)):
            note = dict(self.note, title=title, message="Expected 7\npassword=FAKE")
            with self.subTest(title=title, enabled=enabled), self.assertRaisesRegex(ValueError, "sensitive"):
                self.read([note], dict(TARGET, ci_diagnostics=enabled))
        self.log.assert_not_called()

    def test_ordinary_annotations_are_opt_in_and_marked_payload_stays_compatible(self):
        with self.assertRaises(ValueError):
            self.read([self.note], dict(TARGET, ci_diagnostics=False))
        self.assertEqual(self.read([self.note]), dict(check=13, paths=["app.py"], source="annotations",
                                                      report="Expected 7\napp.py"))
        self.assertEqual(self.read([dict(self.note, title="Poteto regression")]),
                         dict(check=13, path="app.py", report="Expected 7"))
        self.log.assert_not_called()

    def test_job_log_maps_paths_and_filters_sensitive_diagnostics(self):
        expected = "/home/runner/work/app/app/test_app.py:5\nAssertionError: mismatch\nExpected 7\nActual 6"
        raw = f"2026-12-13T00:00:01Z {expected}\nActual secret=FAKE\n".encode()
        self.log.return_value = raw
        result = self.read([])
        self.api.assert_called_with("GET", f"repos/{REPO}/actions/jobs/61")
        self.log.assert_called_once_with(REPO, 61)
        self.assertEqual(result, dict(check=13, run=42, job=61, source="job", paths=["test_app.py"],
                                      report=expected, log_sha256=sha256(raw).hexdigest()))

    def test_mismatched_job_or_unmapped_failure_is_rejected(self):
        with patch.dict(self.job, head_sha="b" * 40), self.assertRaisesRegex(ValueError, "does not match"):
            self.read([])
        with patch.dict(self.check, details_url="https://example.invalid/log"), self.assertRaises(ValueError):
            self.read([])
        self.log.assert_not_called()
        for raw in (b"other.py:8: Error", b"app.py:5", b"app.py:5\nError: password=FAKE"):
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, "mapped location"):
                self.log.return_value = raw
                self.read([])


if __name__ == "__main__":
    unittest.main()
