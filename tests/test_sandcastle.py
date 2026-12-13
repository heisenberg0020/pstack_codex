"""Local release-check simulations. All GitHub observations use a fixture binary."""
from hashlib import sha256
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "tools/sandcastle.py"


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / "app"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("remote", "add", "origin", "https://github.com/test/fixture.git")
        (self.repo / "app.py").write_text("print('ready')")
        self.git("add", "app.py")
        self.git("commit", "-qm", "first")
        self.commit = self.git("rev-parse", "HEAD")
        self.config = self.root / "map.json"
        self.config.write_text(json.dumps({"commands": [["{python}", "app.py"]]}))
        self.review = self.root / "review.json"
        self.set_review()
        self.out = self.root / "proof"
        (self.root / "git").symlink_to(shutil.which("git"))
        stub = self.root / "gh"
        stub.write_text(f"#!{sys.executable}\n" + """
import json
import sys
from pathlib import Path
folder = Path(__file__).parent
assert sys.argv[1:5] == ['api', '--hostname', 'github.com', '--method']
method, endpoint = sys.argv[5:7]
assert endpoint.startswith("repos/test/fixture/")
endpoint = endpoint.removeprefix("repos/test/fixture/")
with (folder/"calls").open("a") as log:
    print(method, endpoint, file=log)
if method == "GET":
    if endpoint == "git/ref/tags/v1.2.3":
        tag, = json.loads((folder/"tags").read_text())
        if (folder/"before").exists() or ((folder/"after").exists() and (folder/"sent").exists()):
            tag["object"]["sha"] = "0" * 40
        print(json.dumps(tag))
    elif endpoint == "releases?per_page=100":
        assert sys.argv[7:] == ["--paginate", "--slurp"]
        print((folder/"releases").read_text())
    else:
        name = {"pulls/38":"pull", "git/ref/heads/main":"main",
                "git/matching-refs/tags/v1.2.3":"tags"}[endpoint]
        print((folder / name).read_text())
else:
    assert method == "POST" and sys.argv[7:] == ["--input", "-"]
    body = json.load(sys.stdin)
    with (folder/"requests").open("a") as log:
        print(json.dumps(body), file=log)
    if endpoint == "git/refs":
        created = dict(ref=body["ref"], object=dict(type="commit", sha=body["sha"]))
        (folder/"tags").write_text(json.dumps([created]))
        if (folder/"object").exists():
            review = folder/"review.json"
            review.write_text(json.dumps(json.loads(review.read_text()) | {"objections":["stop"]}))
        print(json.dumps(created))
    else:
        assert endpoint == "releases"
        (folder/"sent").touch()
        if (folder/"ambiguous").exists():
            sys.exit(1)
        print(json.dumps(body | {"html_url":"https://github.com/test/fixture/releases/tag/v1.2.3"}))
""")
        stub.chmod(0o700)

    def git(self, *args):
        return subprocess.check_output(["git", "-c", "user.name=QA", "-c", "user.email=qa@example.invalid",
                                        "-c", "commit.gpgsign=false", *args], cwd=self.repo, text=True).strip()

    def set_review(self, objections=None, version="v1.2.3"):
        self.review.write_text(json.dumps(dict(commit=self.commit, version=version, objections=objections or [])))

    def call(self, expected, *argv):
        env = dict(os.environ, PATH=str(self.root))
        process = subprocess.run([sys.executable, "-IB", CLI, *argv, "--out", self.out], timeout=30,
                                 capture_output=True, env=env)
        answer = json.loads(process.stdout)
        log = self.out / "qa/command-0.log"
        if log.is_file() and "sandbox_apply: Operation not permitted" in log.read_text():
            self.skipTest("Host disallows nested sandbox-exec")
        self.assertEqual(answer["status"], expected, answer)
        code = {"ready_for_review": 0, "simulated": 0, "regression": 1,
                "prerelease_created": 0, "release_created": 0}.get(expected, 2)
        self.assertEqual(process.returncode, code)
        return answer

    def prepare(self, expected="ready_for_review", *args):
        return self.call(expected, "prepare", "--repo", self.repo, "--commit", self.commit,
                         "--map", self.config, "--version", "v1.2.3", "--review", self.review, *args)

    def simulate(self, status, digest):
        return self.call(status, "simulate", "--confirm", digest)

    def test_release_and_duplicate(self):
        prepared = self.prepare()
        digest = sha256((self.out / "candidate.json").read_bytes()).hexdigest()
        self.assertEqual(prepared["digest"], digest)
        self.assertEqual(sha256((self.out / "source.tar").read_bytes()).hexdigest(), prepared["source_sha256"])
        self.simulate("blocked", "1" * 64)
        self.assertFalse((self.out / "simulation.json").exists())
        result = self.simulate("simulated", digest)
        self.assertIs(result["published"], False)
        self.simulate("already_attempted", digest)
        self.assertEqual(json.loads((self.out / "simulation.json").read_bytes()), result)
        self.assertEqual(self.git("tag"), "")
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_objector_blocks_before_running_and_after_approval(self):
        self.set_review(["data loss"])
        self.prepare("paused")
        self.assertFalse((self.out / "qa").exists())
        self.out = self.root / "second"
        self.set_review()
        digest = self.prepare()["digest"]
        self.set_review(["pending issue"])
        self.simulate("paused", digest)
        self.set_review(version="v1.2.4")
        self.simulate("blocked", digest)
        self.set_review()
        self.git("commit", "--allow-empty", "-qm", "move HEAD")
        self.simulate("blocked", digest)
        self.assertFalse((self.out / "simulation.json").exists())

    def test_missing_or_ambiguous_feedback_and_existing_tag(self):
        self.review.write_text('{"objections":["stop"],"objections":[],"version":"v1.2.3","commit":"' +
                               self.commit + '"}')
        self.prepare("blocked")
        self.assertFalse((self.out / "qa").exists())
        self.review.unlink()
        self.out = self.root / "missing"
        self.prepare("blocked")
        self.set_review()
        self.git("tag", "v1.2.3")
        self.out = self.root / "tagged"
        self.prepare("blocked")

    def test_tampered_files_never_create_receipt(self):
        digest = self.prepare()["digest"]
        for name in ("candidate.json", "qa/report.json", "qa/command-0.log", "source.tar"):
            file = self.out / name
            raw = file.read_bytes()
            file.write_bytes(raw + b" ")
            self.simulate("blocked", digest)
            self.assertFalse((self.out / "simulation.json").exists())
            file.write_bytes(raw)

    def test_regression_dispatch(self):
        self.config.write_text(json.dumps({"commands": [["{python}", "-c", "raise SystemExit(9)"]]}))
        result = self.prepare("regression")
        ticket = json.loads((self.out / result["dispatch"]).read_bytes())
        self.assertIn(self.commit, (self.out / result["report"]).read_text())
        self.assertEqual(ticket["checks"][0]["exit"], 9)
        self.assertFalse((self.out / "candidate.json").exists())
        self.assertFalse((self.out / "source.tar").exists())
        replay = subprocess.run([*ticket["replay"][:-1], self.root / "replay"], capture_output=True, timeout=10)
        self.assertEqual(replay.returncode, 1)
        self.assertEqual(json.loads(replay.stdout)["error"], ticket["error"])

    def prepared_remote(self):
        pull = {"base": {"repo": {"full_name": "test/fixture"}, "ref": "main"},
                "number": 38, "draft": False, "merged": True, "merge_commit_sha": self.commit}
        (self.root / "pull").write_text(json.dumps(pull))
        (self.root / "main").write_text(json.dumps({"ref": "refs/heads/main", "object": {"sha": self.commit}}))
        (self.root / "tags").write_text("[]")
        (self.root / "releases").write_text("[[]]")
        return self.prepare("ready_for_review", "--repository", "test/fixture", "--pr", "38")["digest"]

    def publish(self, status, digest, repository="test/fixture"):
        return self.call(status, "publish", "--repository", repository, "--confirm", digest)

    def test_explicit_stable_release_requires_exact_version_and_cannot_repeat(self):
        digest = self.prepared_remote()
        args = ["publish", "--repository", "test/fixture", "--confirm", digest, "--stable-version"]
        self.call("blocked", *args, "v1.2.4")
        self.assertFalse((self.root / "requests").exists())
        self.call("release_created", *args, "v1.2.3")
        self.publish("already_attempted", digest)
        tag, release = map(json.loads, (self.root / "requests").read_text().splitlines())
        self.assertEqual(tag["sha"], self.commit)
        self.assertIs(release["prerelease"], False)
        self.assertIs(release["draft"], False)
        self.assertEqual(release["make_latest"], "false")

    def test_explicit_prerelease_once(self):
        digest = self.prepared_remote()
        self.publish("blocked", digest, "other/repo")
        self.publish("blocked", "a" * 64)
        self.set_review(["stop"])
        self.publish("paused", digest)
        self.set_review()
        (self.root / "releases").write_text('[[], [{"tag_name":"v1.2.3"}]]')
        self.publish("blocked", digest)
        (self.root / "releases").write_text("[[]]")
        (self.root / "tags").write_text('[{"ref":"refs/tags/v1.2.3"}]')
        self.publish("blocked", digest)
        self.assertFalse((self.root / "requests").exists())
        (self.root / "tags").write_text("[]")
        self.publish("prerelease_created", digest)
        self.publish("already_attempted", digest)
        tag, release = map(json.loads, (self.root / "requests").read_text().splitlines())
        self.assertEqual(tag, {"ref":"refs/tags/v1.2.3", "sha":self.commit})
        self.assertEqual(release["target_commitish"], self.commit)
        self.assertIs(release["prerelease"], True)
        self.assertIs(release["draft"], False)
        self.assertEqual(release["make_latest"], "false")
        exact = "GET git/ref/tags/v1.2.3"
        self.assertEqual((self.root / "calls").read_text().splitlines()[-3:], [exact, "POST releases", exact])

    def test_exact_tag_moves_immediately_before_or_after_release(self):
        for flag, writes in (("before", 1), ("after", 2)):
            self.out = self.root / f"{flag}-proof"
            digest = self.prepared_remote()
            (self.root / flag).touch()
            self.publish("needs_reconciliation", digest)
            self.publish("already_attempted", digest)
            self.assertTrue((self.out / "release-intent.json").exists())
            self.assertFalse((self.out / "published.json").exists())
            requests = self.root / "requests"
            self.assertEqual(len(requests.read_text().splitlines()), writes)
            requests.unlink()
            (self.root / flag).unlink()

    def test_ambiguous_release_and_new_objection_stop(self):
        for flag, state, count in (("object", "paused", 1), ("ambiguous", "needs_reconciliation", 2)):
            self.out = self.root / (flag + "-proof")
            self.set_review()
            digest = self.prepared_remote()
            (self.root / flag).touch()
            self.publish(state, digest)
            self.publish("already_attempted", digest)
            self.assertFalse((self.out / "published.json").exists())
            requests = self.root / "requests"
            self.assertEqual(len(requests.read_text().splitlines()), count)
            requests.unlink()
            (self.root / flag).unlink()

    def test_optional_github_must_be_merged_and_main_still_pinned(self):
        remote = ("--repository", "test/fixture", "--pr", "38")
        pr = {"base": {"repo": {"full_name": "test/fixture"}, "ref": "main"},
              "number": 38, "draft": False, "merged": False, "merge_commit_sha": self.commit}
        ref = {"ref": "refs/heads/main", "object": {"sha": self.commit}}
        (self.root / "pull").write_text(json.dumps(pr))
        (self.root / "main").write_text(json.dumps(ref))
        self.prepare("blocked", *remote)
        self.assertFalse((self.out / "qa").exists())
        self.out = self.root / "merged"
        (self.root / "pull").write_text(json.dumps(pr | {"merged": True}))
        digest = self.prepare("ready_for_review", *remote)["digest"]
        ref["object"]["sha"] = "b" * 40
        (self.root / "main").write_text(json.dumps(ref))
        self.simulate("blocked", digest)
        self.assertFalse((self.out / "simulation.json").exists())


if __name__ == "__main__":
    unittest.main()
