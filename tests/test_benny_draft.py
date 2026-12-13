"""Exercise reviewed draft publication in temporary Git and a simulated GitHub."""
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha1
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_benny_case as protocol
import benny_case
import benny_draft

REPOSITORY = "sample/app"
ROOT = f"repos/{REPOSITORY}"
URL = f"https://github.com/{REPOSITORY}"


def object_sha(kind, data):
    return sha1(f"{kind} {len(data)}\0".encode() + data).hexdigest()


class FakeGitHub:
    def __init__(self, baseline):
        self.baseline = baseline
        self.base = baseline
        self.sha = "a" * 40
        self.ref = None
        self.pr = None
        self.posts = []
        self.entries = None
        self.fail_pr_once = False

    def __call__(self, method, path, payload=None):
        if method == "POST":
            self.posts.append(path)
        if (method, path) == ("GET", ROOT):
            return {"full_name": REPOSITORY}
        if (method, path) == ("GET", f"{ROOT}/git/ref/heads/main"):
            return {"ref": "refs/heads/main", "object": {"sha": self.base}}
        if method == "GET" and path.startswith(f"{ROOT}/pulls?"):
            return [self.pr] if self.pr else []
        if method == "GET" and path.startswith(f"{ROOT}/git/matching-refs/heads/benny/"):
            return [self.ref] if self.ref else []
        if (method, path) == ("POST", f"{ROOT}/git/trees"):
            self.entries = payload["tree"]
            blobs = {"app.py": self.entries[0]["content"], "test.py": "print('OK')\n"}
            data = b"".join(f"100644 {name}\0".encode() + bytes.fromhex(object_sha("blob", body.encode()))
                            for name, body in sorted(blobs.items()))
            self.tree = object_sha("tree", data)
            return {"sha": self.tree}
        if (method, path) == ("POST", f"{ROOT}/git/commits"):
            self.commit = {"sha": self.sha, "parents": [{"sha": sha} for sha in payload["parents"]],
                           "tree": {"sha": payload["tree"]}, "message": payload["message"]}
            return self.commit
        if (method, path) == ("GET", f"{ROOT}/git/commits/{self.sha}"):
            return self.commit
        if (method, path) == ("POST", f"{ROOT}/git/refs") and self.ref is None:
            self.ref = {"ref": payload["ref"], "object": {"sha": payload["sha"]}}
            return self.ref
        if (method, path) == ("POST", f"{ROOT}/pulls") and self.pr is None:
            if self.fail_pr_once:
                self.fail_pr_once = False
                raise subprocess.CalledProcessError(1, "simulated offline GitHub")
            self.title = payload["title"]
            self.body = payload["body"]
            repo = {"full_name": REPOSITORY}
            self.pr = {"number": 12, "html_url": URL + "/pull/12", "draft": payload["draft"],
                       "head": {"ref": payload["head"], "repo": repo, "sha": self.ref["object"]["sha"]},
                       "base": {"ref": payload["base"], "repo": repo}}
            return self.pr
        raise AssertionError((method, path, payload))


class DraftTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "app"
        self.repo.mkdir()
        self.original = "n = int(input())\nprint(n-1 if n else 0)\n"
        (self.repo / "app.py").write_text(self.original)
        (self.repo / "test.py").write_text("print('OK')\n")
        self.git("init", "-q")
        self.git("remote", "add", "origin", URL + ".git")
        self.git("add", "app.py", "test.py")
        self.git("commit", "-qm", "baseline")
        self.baseline = self.git("rev-parse", "HEAD")
        self.index = (self.repo / ".git/index").read_bytes()
        self.map = self.root / "map.json"
        benny_case.save(self.map, dict(repository=REPOSITORY, entry="app.py", editable=["app.py"],
                                       support=["test.py"], tests=["test.py"]))
        self.addCleanup(patch.stopall)
        self.exercise = patch("benny_case.exercise", side_effect=lambda files, *_:
                              protocol.evidence("3\n" if "n+1" in files["app.py"] else "1\n")).start()
        self.forge = FakeGitHub(self.baseline)
        self.api = patch("benny_draft.github", side_effect=self.forge).start()
        self.fetch = patch("benny_draft.fetch_issue", side_effect=AssertionError("Unexpected issue request")).start()
        self.case = self.reviewed("--text", "private feedback marker")

    def git(self, *args):
        return subprocess.check_output(["git", "-c", "user.name=Local", "-c", "user.email=local@example.invalid",
                                        "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
                                       cwd=self.repo, text=True).strip()

    def reviewed(self, *input_args):
        began = benny_case.process(benny_case.parse(["investigate", "--repo", str(self.repo), "--map",
                                   str(self.map), "--out", str(self.root / "cases"), *input_args]))
        folder = Path(began["case"])
        for role, reply in [("triage", protocol.TRIAGE), ("repair", protocol.REPAIR), ("review", protocol.REVIEW)]:
            benny_case.save(folder / f"{role}.json", reply)
            final = benny_case.process(benny_case.parse(["continue", str(folder)]))
        self.assertEqual(final["status"], "ready_for_review")
        return folder

    def invoke(self, *flags, case=None):
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            try:
                code = benny_draft.main([str(case or self.case), *flags])
            except SystemExit as exc:
                return exc.code, err.getvalue()
        return code, json.loads(out.getvalue() if code == 0 else err.getvalue())

    def publish(self, **kwargs):
        return self.invoke("--publish", "--repository", REPOSITORY, **kwargs)

    def test_preview_is_local_and_publish_requires_matching_explicit_repository(self):
        self.exercise.reset_mock()
        code, preview = self.invoke()
        self.assertEqual((code, preview["status"], preview["files"]), (0, "draft_preview", ["app.py"]))
        self.assertEqual(self.exercise.call_count, 2)
        self.assertEqual(self.invoke("--publish")[0], 2)
        self.assertEqual(self.invoke("--publish", "--repository", "other/app")[0], 1)
        self.assertEqual(self.invoke("--pub", "--repository", REPOSITORY)[0], 2)
        self.api.assert_not_called()
        self.fetch.assert_not_called()

    def test_preview_shows_exact_outgoing_copy_without_private_feedback(self):
        code, preview = self.invoke()
        self.assertEqual(code, 0)
        self.api.assert_not_called()
        self.fetch.assert_not_called()
        self.assertTrue(preview["title"].strip() and preview["body"].strip())
        self.assertNotIn("private feedback marker", preview["title"] + preview["body"])
        self.assertEqual(self.publish()[0], 0)
        self.assertEqual((preview["title"], preview["body"]), (self.forge.title, self.forge.body))

    def test_draft_is_same_repository_and_idempotent(self):
        code, receipt = self.publish()
        self.assertEqual((code, receipt["status"], receipt["url"], receipt["draft"]),
                         (0, "draft_created", URL + "/pull/12", True))
        self.forge.base = "b" * 40
        self.assertEqual(self.publish()[1]["status"], "draft_exists")
        self.assertEqual(self.forge.posts, [ROOT + suffix for suffix in
                         ("/git/trees", "/git/commits", "/git/refs", "/pulls")])
        self.assertEqual(self.forge.entries, [dict(path="app.py", mode="100644", type="blob",
                                                  content=self.original.replace("n-1", "n+1"))])
        self.assertNotIn("private feedback marker", self.forge.body)
        self.assertEqual((self.repo / "app.py").read_text(), self.original)
        self.assertEqual((self.repo / ".git/index").read_bytes(), self.index)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.baseline)
        self.assertEqual(len(self.git("show-ref").splitlines()), 1)

    def test_retry_reuses_an_exact_branch_after_failed_pr_creation(self):
        self.forge.fail_pr_once = True
        self.assertEqual(self.publish()[0], 1)
        self.assertIsNotNone(self.forge.ref)
        self.assertEqual(self.publish()[1]["status"], "draft_created")
        self.assertEqual(self.forge.posts.count(ROOT + "/git/refs"), 1)

    def test_remote_base_mismatch_and_tampered_case_never_publish(self):
        self.forge.base = "b" * 40
        self.assertEqual(self.publish()[0], 1)
        self.assertEqual(self.forge.posts, [])
        self.api.reset_mock()
        (self.case / "candidate.patch").write_text("out-of-scope correction")
        self.assertEqual(self.publish()[0], 1)
        self.api.assert_not_called()

    def test_issue_snapshot_checks_new_owner_before_any_write(self):
        issue = {"number": 5, "state": "open", "title": "Defect", "html_url": URL + "/issues/5"}
        event = self.root / "event.json"
        event.write_text(json.dumps(issue))
        case = self.reviewed("--event", str(event))
        self.fetch.side_effect = None
        self.fetch.return_value = json.dumps(dict(issue, assignees=[{"login": "someone"}]))
        self.assertEqual(self.publish(case=case)[0], 1)
        self.fetch.assert_called_once_with(REPOSITORY, 5)
        self.assertEqual(self.forge.posts, [])

    def test_unrelated_existing_remote_branch_is_never_overwritten(self):
        self.forge.ref = {"ref": f"refs/heads/benny/{self.case.name}", "object": {"sha": self.forge.sha}}
        self.forge.commit = {"sha": self.forge.sha, "parents": [{"sha": "b" * 40}],
                             "tree": {"sha": "c" * 40}, "message": "Unrelated work"}
        self.assertEqual(self.publish()[0], 1)
        self.assertEqual(self.forge.posts, [])


if __name__ == "__main__":
    unittest.main()
