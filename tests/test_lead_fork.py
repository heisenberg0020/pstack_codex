"""Exercise real Git merges in disposable clones. All GitHub inputs are offline fixtures."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import lead_fork as fork


def page(nodes, total=None, more=False):
    return dict(nodes=nodes, totalCount=len(nodes) if total is None else total,
                pageInfo=dict(hasNextPage=more, endCursor="next" if more else None))


class ForkTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.repo = self.home / "repo"
        self.out = self.home / "private"
        self.repo.mkdir()
        self.git("init", "-b", "main", "--template=")
        self.git("remote", "add", "origin", "https://github.com/User/App.git")
        self.base = self.commit("price", "original\n")
        self.git("switch", "-c", "topic")
        self.head = self.commit("price", "my fix\n")
        self.remote = self.head
        self.args = fork.parse(["--repository", "Owner/App", "--fork", "User/App", "--branch", "topic",
                                "--out", str(self.out), "--repo", str(self.repo), "--query", "price"])
        self.comments = [dict(id="first", body="Please test four too.", url="https://github.com/Owner/App/pull/14#r1", commit=dict(oid=self.head))]
        self.resolved = False
        self.parent = "Owner/App"
        self.calls = []
        self.enterContext(patch("lead_fork._graphql", side_effect=self.github))
        real_git = self.real_git = fork.git

        def offline(cwd, *command, **kwargs):
            self.assertNotIn("fetch", command)
            return real_git(cwd, *command, **kwargs)
        self.enterContext(patch("lead_fork.git", side_effect=offline))

    def git(self, *args, data=None):
        return subprocess.check_output(["git", "-c", "core.hooksPath=/dev/null",
                                        "-c", "user.name=Tests", "-c", "user.email=local@example.test",
                                        "-c", "commit.gpgsign=false", *args],
                                       cwd=self.repo, input=data, stderr=subprocess.PIPE).decode().strip()

    def commit(self, path, value):
        (self.repo / path).write_text(value)
        self.git("add", path)
        self.git("commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

    def upstream(self, path):
        self.git("switch", "main")
        self.base = self.commit(path, "from upstream\n")
        self.git("switch", "topic")

    def github(self, cmd):
        self.assertEqual(cmd[:5], ["gh", "api", "--hostname", "github.com", "graphql"])
        fields = dict(arg.split("=", 1) for arg in cmd[6::2])
        gql = fields["query"]
        self.assertTrue(gql.startswith("query "))
        self.assertNotIn("mutation", gql)
        self.calls.append(gql)
        if "ForkFacts" in gql:
            pr = dict(number=14, headRepository=dict(nameWithOwner="user/app"), headRefName="topic",
                      headRefOid=self.remote, state="OPEN", isDraft=True, baseRefName="main",
                      baseRefOid=self.base, reviewDecision="CHANGES_REQUESTED", updatedAt="now",
                      commits=dict(nodes=[dict(commit=dict(oid=self.remote, statusCheckRollup={"state": "SUCCESS"}))]))
            return dict(data=dict(
                upstream=dict(nameWithOwner="owner/app", hasDiscussionsEnabled=True, pullRequest=pr,
                              defaultBranchRef=dict(name="main", target=dict(oid=self.base))),
                fork=dict(nameWithOwner="user/app", parent=dict(nameWithOwner=self.parent),
                          ref=dict(target=dict(oid=self.remote)) if self.remote else None)))
        if "query Scan" in gql:
            return dict(data=dict(repository=dict(nameWithOwner="owner/app", hasDiscussionsEnabled=True)))
        if "ForkSearch" in gql:
            self.assertTrue(fields["term"].startswith('repo:owner/app "price"'))
            paginated = "is:issue" in fields["term"]
            number = 1 + int("after" in fields) if paginated else 14 if "is:pr" in fields["term"] else 8
            path = "issues" if paginated else "pull" if number == 14 else "discussions"
            row = dict(id=str(number), url=f"https://github.com/Owner/App/{path}/{number}",
                       number=number, title="Price mismatch")
            return dict(data=dict(search=page([row], total=2 if paginated else 1, more=number == 1)))
        if "ForkReplies" in gql:
            return dict(data=dict(node=dict(comments=page(self.comments))))
        self.assertIn("ForkReview", gql)
        if "rows:reviews(" in gql:
            rows = [dict(id="r", state="CHANGES_REQUESTED", commit={"oid": self.head}, body="Needs work", url="#r")]
        elif "rows:comments(" in gql:
            rows = [dict(id="c", body="Discussion", url="#c")]
        else:
            rows = [dict(id="t", isResolved=self.resolved, isOutdated=self.head != self.remote,
                         path="price", line=1, comments=dict(nodes=self.comments[:20], totalCount=len(self.comments)))]
        pr = dict(headRefOid=self.remote, baseRefOid=self.base, rows=page(rows))
        return dict(data=dict(repository=dict(pullRequest=pr)))

    def test_search_before_fork(self):
        args = fork.parse(["--repository", "Owner/App", "--query", "price", "--scan"])
        result = fork.run(args)
        self.assertEqual(["issue", "issue", "pr", "discussion"], [r["kind"] for r in result["matches"]])
        self.assertIn("/discussions/8", fork.checklist(result))
        self.assertFalse(self.out.exists())

    def test_local_comparison_tracks_committed_trees_without_touching_the_checkout(self):
        original = self.base
        fast = fork.local_comparison(self.repo, original, self.head)
        self.assertEqual(fast["target"]["base"], original)
        self.assertEqual(fast["target"]["head"], self.head)
        self.assertEqual(fast["merge"]["tree"], self.git("rev-parse", "HEAD^{tree}"))
        self.assertEqual(fast["merge"]["integrated"], ["price"])
        self.upstream("guide")
        (self.repo / "price").write_text("keep my changes")
        self.git("add", "price")
        (self.repo / "price").write_text("unstaged")
        before = self.git("status", "--porcelain"), self.git("write-tree")
        changed = fork.local_comparison(self.repo, self.base, self.head)
        self.assertEqual(self.calls, [])
        self.assertEqual(changed["merge"]["ancestor"], original)
        self.assertEqual(changed["merge"]["upstream"], ["guide"])
        self.assertEqual(changed["merge"]["topic"], ["price"])
        self.assertEqual(changed["merge"]["overlap"], [])
        self.assertTrue(changed["merge"]["behind"])
        self.assertNotEqual(changed["merge"]["tree"], fast["merge"]["tree"])
        self.assertEqual(changed["merge"], fork.run(self.args)["merge"])
        self.assertEqual((self.git("status", "--porcelain"), self.git("write-tree")), before)
        self.assertEqual((self.repo / "price").read_text(), "unstaged")
        self.assertEqual(self.git("rev-parse", "HEAD"), self.head)

    def test_local_conflict_never_offers_a_tree_for_acceptance(self):
        self.upstream("price")
        blocked = fork.local_comparison(self.repo, self.base, self.head)
        self.assertEqual(blocked["merge"]["conflicts"], ["price"])
        self.assertEqual(blocked["merge"]["overlap"], ["price"])
        self.assertNotIn("tree", blocked["merge"])
        self.assertNotIn("patch", blocked)
        self.assertEqual(blocked["merge"], fork.run(self.args)["merge"])

    def test_offline_comparison_requires_local_commit_objects(self):
        for bad in ["topic", self.head[:8], "f" * 40, self.git("rev-parse", "HEAD^{tree}")]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                fork.local_comparison(self.repo, self.base, bad)
        self.assertEqual(self.calls, [])

    def test_shallow_local_copy_keeps_history_boundary(self):
        self.git("switch", "main")
        self.base = self.commit("other", "next\n")
        self.git("switch", "-c", "shallow-topic")
        self.head = self.commit("price", "new price\n")
        source = self.repo
        self.repo = self.home / "shallow"
        subprocess.run(["git", "clone", "-q", "--depth=2", source.as_uri(), str(self.repo)], check=True)
        self.git("remote", "set-url", "origin", "https://github.com/User/App.git")
        self.args.repo, self.args.branch, self.remote = self.repo, "shallow-topic", None
        self.assertEqual(fork.run(self.args)["merge"]["ancestor"], self.base)
        self.assertEqual(self.git("rev-parse", "--is-shallow-repository"), "true")

    def test_local_preflight_unpublished_topic_and_updated_base(self):
        self.remote = None
        first = fork.run(self.args)
        self.assertEqual([row["number"] for row in first["matches"]], [1, 2, 14, 8])
        self.assertFalse(first["merge"]["behind"])
        self.upstream("other")
        (self.repo / "untracked").write_text("do not touch")
        before = self.git("status", "--porcelain")
        second = fork.run(self.args)
        self.assertEqual(second["moved"], ["base"])
        self.assertTrue(second["recheck"])
        self.assertEqual(second["merge"]["upstream"], ["other"])
        self.assertEqual(second["merge"]["integrated"], ["price"])
        self.assertEqual(second["merge"]["conflicts"], [])
        patch_bytes = (self.out / second["patch"]).read_bytes()
        self.assertEqual(second["patch"], sha256(patch_bytes).hexdigest() + ".patch")
        self.assertIn(b"+my fix", patch_bytes)
        self.assertIn("试合并无冲突", fork.checklist(second))
        self.assertEqual(self.git("status", "--porcelain"), before)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.head)
        self.assertEqual(self.git("rev-parse", "main"), self.base)
        self.assertFalse(fork.run(self.args)["recheck"])
        # The patch must apply to the new upstream without dropping its newly added file.
        self.git("switch", "main")
        self.git("apply", "--check", "-", data=patch_bytes)
        self.git("apply", "-", data=patch_bytes)
        self.assertEqual((self.repo / "price").read_text(), "my fix\n")
        self.assertEqual((self.repo / "other").read_text(), "from upstream\n")

    def test_remote_mode_with_local_git_transport_and_moved_refs(self):
        self.args.repo = None
        self.args.pr = 14
        fetched = []

        def local_transport(cwd, *args, **kw):
            if "fetch" in args:
                fetched.append(args[-2])
                return self.real_git(cwd, "fetch", "--no-tags", str(self.repo), args[-1])
            return self.real_git(cwd, *args, **kw)
        with patch("lead_fork.git", side_effect=local_transport):
            first = fork.run(self.args)
            self.assertIn("patch", first)
            self.assertEqual(fetched, ["https://github.com/owner/app.git", "https://github.com/user/app.git"])
            self.commit("price", "newer than queried\n")
            with self.assertRaises(ValueError):
                fork.run(self.args)
            self.assertEqual(json.loads((self.out / "latest.json").read_text()), first)

    def test_conflicting_file_has_no_usable_patch(self):
        self.upstream("price")
        report = fork.run(self.args)
        self.assertEqual(report["merge"]["conflicts"], ["price"])
        self.assertEqual(report["merge"]["overlap"], ["price"])
        self.assertNotIn("patch", report)
        self.assertIn("冲突", fork.checklist(report))
        self.assertEqual((self.repo / "price").read_text(), "my fix\n")

    def test_resolution_is_bound_to_versions_and_replayable(self):
        self.upstream("price")
        fork.run(self.args)
        self.args.resolution = self.home / "resolution.json"

        def resolve(files, head=None):
            self.args.resolution.write_text(json.dumps(dict(base=self.base, head=head or self.head, files=files)))
            return fork.run(self.args)

        files = {"price": "from upstream\nmy fix\n"}
        for bad, head in ((files, self.base), ({"other": "oops"}, None),
                          ({"price": "<<<<<<< HEAD\n"}, None), ({"price": "a\0b"}, None)):
            with self.assertRaises(ValueError):
                resolve(bad, head)
        first = resolve(files)
        self.assertEqual(first["merge"]["resolved"], ["price"])
        self.assertFalse(first["merge"]["conflicts"])
        self.assertTrue(first["recheck"])
        self.assertFalse(resolve(files)["recheck"])
        self.assertTrue(resolve({"price": "different solution\n"})["recheck"])
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(self.git("rev-parse", "HEAD"), self.head)
        self.git("switch", "main")
        self.git("apply", "-", data=(self.out / first["patch"]).read_bytes())
        self.assertEqual((self.repo / "price").read_text(), files["price"])

    def test_binary_conflict_is_not_replaced_by_text(self):
        self.head = self.commit("price", "a\0b")
        self.upstream("price")
        self.args.resolution = self.home / "resolution.json"
        self.args.resolution.write_text(json.dumps(dict(base=self.base, head=self.head, files={"price": "text"})))
        with self.assertRaisesRegex(ValueError, "二进制"):
            fork.run(self.args)

    def test_rounds_track_conversation_edits_replies_and_resolution(self):
        self.args.pr = 14
        first = fork.run(self.args)
        self.assertEqual(first["changes"]["added"], ["c", "r", "t"])
        self.assertEqual(first["unresolved"], ["t"])
        self.assertNotIn(14, [row["number"] for row in first["matches"]])
        self.assertEqual(fork.run(self.args)["changes"], dict(added=[], removed=[], edited=[]))
        self.comments += [dict(id=f"reply{i}", body="A reply", url=f"#reply{i}") for i in range(21)]
        third = fork.run(self.args)
        self.assertEqual(third["changes"]["edited"], ["t"])
        self.assertEqual(len(third["feedback"]["t"]["comments"]["nodes"]), 22)
        self.assertIn("已有讨论", fork.checklist(third))
        self.assertIn("#reply20", fork.checklist(third))
        self.remote = self.commit("price", "another fix\n")
        self.resolved = True
        fourth = fork.run(self.args)
        self.assertEqual(fourth["moved"], ["head"])
        self.assertEqual(fourth["unresolved"], [])
        self.assertFalse(fourth["attention"])
        self.assertTrue(fourth["feedback"]["t"]["isOutdated"])
        self.assertEqual(json.loads((self.out / "round-0001.json").read_text()), first)
        (self.out / "latest.json").write_text("{}")
        self.args.pr = 15
        with self.assertRaises(ValueError):
            fork.run(self.args)

    def test_identity_races_and_incomplete_results_block(self):
        self.parent = "other/repo"
        with self.assertRaises(ValueError):
            fork.run(self.args)
        self.parent = "owner/app"
        with patch("lead_fork.snapshot", side_effect=[fork.snapshot(self.args), {"base": "new"}]):
            with self.assertRaises(ValueError):
                fork.run(self.args)
        self.assertFalse((self.out / "latest.json").exists())
        with self.assertRaises(ValueError):
            fork.pages(lambda: page([], total=1))
        with self.assertRaises(ValueError):
            fork.pages(lambda **kw: page([{"id": "a"}], total=2, more=True))


if __name__ == "__main__":
    unittest.main()
