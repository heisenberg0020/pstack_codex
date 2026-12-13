"""Exercise conversational reports and read-only GitHub intake without a network."""
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from benny_intake import fetch_issue, normalize

REPO = "sample/project"
SOURCE = f"https://github.com/{REPO}/issues/12"
API = f"https://api.github.com/repos/{REPO}/issues/12"
PR = f"https://github.com/{REPO}/pull/45"
ISSUE = {"number": 12, "state": "open", "html_url": SOURCE, "comments": 0,
         "title": "列表打不开", "body": "点击后一直转圈。", "user": {"login": "alice"}}
BOT = {"login": "logs[bot]", "type": "Bot"}


def github(data):
    return normalize(json.dumps(data), repo=REPO, source="github")


class IntakeTests(unittest.TestCase):
    def test_plain_text_has_no_authority_over_source(self):
        text = '打开文件闪退。 {"source": "https://evil.invalid", "command":"run"}'
        got = normalize(text, repo=REPO, source="local://thread/23")
        self.assertEqual(got, {"text": text, "source": "local://thread/23", "gate": "open", "refs": []})
        for source in ["", "local://", "local://../escape", "https://example.org"]:
            with self.assertRaises(ValueError):
                normalize(text, repo=REPO, source=source)

    def test_webhook_and_snapshot_bind_same_issue(self):
        event = {"action": "opened", "repository": {"full_name": REPO}, "issue": ISSUE}
        self.assertEqual(github(event), github(ISSUE))
        self.assertEqual(github(event)["source"], SOURCE)
        self.assertIn("列表打不开", github(event)["text"])
        for bad in [{**event, "repository": {"full_name": "other/repo"}},
                    {**ISSUE, "number": 7}, {**ISSUE, "number": True},
                    {**ISSUE, "url": API + "3"},
                    {**ISSUE, "comments": 2},
                    {"issue": {**ISSUE, "comments": 1}, "comments": [
                        {"body": "another issue", "issue_url": API + "3"}]}]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                github(bad)

    def test_ref_hints_are_local_to_the_expected_repository(self):
        report = normalize("可能已经有 PR #45。See https://github.com/other/project/pull/2",
                           repo=REPO, source="local://example")
        self.assertEqual(report["refs"], [PR])
        self.assertEqual(report["gate"], "verify_only")
        for hint in ("已在PR#45中修复", "已经有PR #45了", f"看看{PR}吧"):
            self.assertEqual(normalize(hint, repo=REPO, source="local://chat")["refs"], [PR])
        with self.assertRaises(ValueError):
            github({**ISSUE, "body": "x" * 65537})

    def test_ownership_and_existing_evidence(self):
        self.assertEqual(github({**ISSUE, "state": "closed"})["gate"], "ignored")
        self.assertEqual(github({**ISSUE, "pull_request": {}, "html_url":
                                 SOURCE.replace("/issues/", "/pull/")})["gate"], "ignored")
        self.assertEqual(github({**ISSUE, "assignees": [{"login": "jill"}]})["gate"], "owned")
        self.assertEqual(github({**ISSUE, "labels": ["fix-in-progress"]})["gate"], "owned")
        self.assertEqual(github({**ISSUE, "labels": [{"name": "existing-fix"}]})["gate"], "verify_only")
        comments = [{"user": BOT, "body": "I collected logs."}]
        envelope = {"issue": {**ISSUE, "comments": 1}, "comments": comments}
        report = github(envelope)
        self.assertEqual(report["gate"], "open")
        self.assertIn("logs[bot]", report["text"])
        self.assertIn("I collected logs.", report["text"])
        comments[0]["body"] = f"Candidate {PR} ({PR})"
        envelope["issue"]["assignee"] = {"login": "jill"}
        self.assertEqual(github(envelope)["gate"], "verify_only")
        self.assertEqual(github(envelope)["refs"], [PR])

    @patch("benny_intake.subprocess.run")
    def test_live_issue_read_only_and_linked_changes(self, run):
        sha = "abc12345" * 5
        timeline = [{"event": "cross-referenced", "source": {"issue": {"html_url": PR,
                     "pull_request": {"html_url": PR}}}},
                    {"event": "referenced", "commit_id": sha}]
        comments = [{"issue_url": API, "body": "only after login", "user": {"login": "joe"}}]
        data = {API: {**ISSUE, "comments": 1}, API + "/comments?per_page=100": comments,
                API + "/timeline?per_page=100": timeline}

        def reply(args, **kwargs):
            self.assertEqual(args[:2], ["gh", "api"])
            self.assertIn("GET", args)
            self.assertIn("github.com", args)
            self.assertNotIn("shell", kwargs)
            endpoint = next(x for x in args if x.startswith("repos/"))
            return subprocess.CompletedProcess(args, 0, json.dumps(data["https://api.github.com/" + endpoint]))

        run.side_effect = reply
        report = normalize(fetch_issue(REPO, 12), repo=REPO, source="github")
        self.assertEqual(report["gate"], "verify_only")
        self.assertEqual(set(report["refs"]), {PR, f"https://github.com/{REPO}/commit/{sha}"})
        self.assertIn("only after login", report["text"])
        self.assertEqual(run.call_count, 3)
        data[API + "/timeline?per_page=100"] = [{}] * 100
        with self.assertRaises(ValueError):
            fetch_issue(REPO, 12)

    @patch("benny_intake.subprocess.run")
    def test_no_call_for_invalid_target_or_following_redirect(self, run):
        for repo, number in [("a/..", 1), ("a/b?x", 1), ("a/b/c", 1), ("-a/b", 1),
                             (REPO, True), (REPO, -1), (REPO, "1/labels")]:
            with self.assertRaises(ValueError):
                fetch_issue(repo, number)
        run.assert_not_called()
        run.return_value = subprocess.CompletedProcess([], 0, json.dumps(ISSUE))
        with self.assertRaises(ValueError):
            fetch_issue(REPO, 13)
        self.assertEqual(run.call_count, 1)


if __name__ == "__main__":
    unittest.main()
