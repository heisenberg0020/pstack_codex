"""Exercise the public commands locally. No real GitHub, Codex or message delivery."""
from io import StringIO
import json
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import benny_feedback as feedback
from benny_case import read, save
from benny_feedback_media import PNG, ffmpeg


def screenshot(width=1, height=1):
    def chunk(name, value):
        return (struct.pack(">I", len(value)) + name + value +
                struct.pack(">I", zlib.crc32(name + value)))
    pixels = (b"\x00" + b"\xff\x00\x00\xff" * width) * height
    return (PNG + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"tEXt", b"Note\x00private") + chunk(b"IDAT", zlib.compress(pixels))
            + chunk(b"IEND", b""))


MISSING = dict(kind="needs_info", gate="open", area="", reason="缺少预期结果 secret999",
               stdin="", wrong_signal="", expected_stdout="", control_stdin="")
REPO = read(ROOT / "examples/feedback/project.json")["repository"]
URL = f"https://github.com/{REPO}/issues/8"
API = f"https://api.github.com/repos/{REPO}/issues/8"


class Commands(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(TemporaryDirectory()))
        self.input = self.tmp / "report.txt"
        self.input.write_text("导出 CSV 乱码，重试仍然乱码")
        self.picture = self.tmp / "附件.png"
        self.picture.write_bytes(screenshot())

    def call(self, verb, *flags):
        default = ["--out", self.tmp / "cases"] if verb == "start" else []
        return feedback.run(feedback.parse(list(map(str, [verb, *flags, *default]))))

    def answer(self, output, response):
        save(Path(output["response"]), response)
        return self.call("continue", output["case"])


class FeedbackTests(Commands):
    def test_full_resolution_local_png_preserves_pixels_without_metadata(self):
        self.picture.write_bytes(screenshot(2880, 1800))
        with patch.dict("os.environ", BENNY_FFMPEG="/missing/bin/ffmpeg"), patch("benny_watch.worker") as model:
            result = self.call("start", "--media", self.picture)
            model.assert_not_called()
        stored = Path(result["media"][0]).read_bytes()
        self.assertEqual(struct.unpack_from(">II", stored, 16), (2880, 1800))
        self.assertNotIn(b"private", stored)
        self.assertEqual(self.picture.read_bytes().split(b"IDAT")[1], stored.split(b"IDAT")[1])

    def test_question_then_followup_retains_media_and_never_sends(self):
        with patch("benny_watch.worker") as worker, patch("benny_feedback_reply.github") as api:
            initial = self.call("start", "--source", "local://chat/x", "--input", self.input,
                                "--media", self.picture)
            self.assertEqual(initial["status"], "awaiting_triage")
            self.assertNotIn(b"private", Path(initial["media"][0]).read_bytes())
            self.assertNotIn(str(self.picture), Path(initial["request"]).read_text())
            report = read(Path(initial["request"]))["data"]["report"]
            self.assertEqual(report["attachments"]["observations"], [])
            result = self.answer(initial, MISSING)
            self.assertEqual(result["reply"]["kind"], "question")
            self.assertNotIn("secret999", result["reply"]["body"])
            self.assertIn("期望", result["reply"]["body"])
            self.assertEqual(self.call("preview", initial["case"])["reply"], result["reply"])
            with self.assertRaises(ValueError):
                self.call("send", initial["case"], "--target", REPO+"#8", "--approve", "abc", "--as-login", "a")
            with patch("sys.stdin", StringIO("期望中文正常显示")):
                follow = self.call("reply", result["case"], "--input", "-")
            self.assertNotEqual(follow["case"], initial["case"])
            item = read(Path(follow["request"]))["data"]["report"]
            self.assertEqual(item["source"], "local://chat/x")
            self.assertIn(self.input.read_text(), item["text"])
            self.assertIn("期望中文正常显示", item["text"])
            self.assertEqual(item["attachments"], report["attachments"])
            Path(follow["media"][0]).write_bytes(b"changed")
            with self.assertRaises(ValueError):
                self.call("continue", follow["case"])
            worker.assert_not_called()
            api.assert_not_called()

    def test_bad_image_missing_runtime_and_symlink_fail_closed(self):
        alias = self.tmp / "alias"
        alias.symlink_to(self.picture)
        with self.assertRaises(ValueError):
            self.call("start", "--media", alias)
        for data in (b"https://example.invalid/bad.png", screenshot()[:-2], b"#EXTM3U"):
            self.picture.write_bytes(data)
            with self.assertRaises(ValueError):
                self.call("start", "--media", self.picture)
        self.picture.write_bytes(b"\x1aE\xdf\xa3...")
        with patch.dict("os.environ", BENNY_FFMPEG="/missing/bin/ffmpeg"):
            with self.assertRaises(ValueError):
                self.call("start", "--media", self.picture)

    def test_jpeg_webm_real_sample_extraction(self):
        try:
            codec = ffmpeg()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        jpg = ROOT / "vendor/pstack/docs/guide/images/recipes.jpg"
        video = self.tmp / "demo.webm"
        subprocess.run([codec, "-loglevel", "error", "-f", "image2pipe", "-c:v", "mjpeg",
                        "-framerate", "2", "-i", "pipe:0", "-threads", "1", "-vf", "scale=160:-2",
                        "-c:v", "libvpx-vp9", "-pix_fmt", "yuv420p", video],
                       input=jpg.read_bytes() * 7, timeout=30, check=True)
        value = self.call("start", "--media", jpg, "--media", video)
        items = read(Path(value["case"]) / "case.json")["attachments"]["items"]
        self.assertEqual([item["kind"] for item in items], ["jpeg", "webm"])
        indices = [f["sample"] for f in items[1]["frames"]]
        self.assertEqual((len(indices), indices[0], indices[-1]), (5, 0, 6))
        for name in value["media"]:
            self.assertTrue(Path(name).read_bytes().startswith(PNG))

    def test_explicit_vision_sends_only_clean_frames_once(self):
        real = subprocess.run
        calls = []

        def cli(command, **kwargs):
            if command[0] != "codex":
                return real(command, **kwargs)
            calls.append(command)
            self.assertIn("read-only", command)
            self.assertIn("shell_tool", command)
            self.assertNotIn("乱码", kwargs["input"])
            frame = Path(command[command.index("--image") + 1])
            self.assertNotIn(b"private", frame.read_bytes())
            save(Path(command[command.index("--output-last-message") + 1]),
                 {"visible": "red", "uncertain": "no label"})
        with patch("subprocess.run", side_effect=cli):
            for _ in range(2):
                value = self.call("start", "--input", self.input, "--media", self.picture, "--vision")
                data = read(Path(value["request"]))["data"]["report"]
                self.assertEqual(data["attachments"]["observations"][0]["visible"], "red")
        self.assertEqual(len(calls), 1)

    def test_similarity_is_advisory_and_semantics_require_opt_in(self):
        old = self.call("start", "--input", self.input)
        self.input.write_text("导出 CSV 是乱码，重试仍然乱码")
        with patch("benny_watch.worker") as model:
            current = self.call("start", "--input", self.input)
            self.assertEqual(current["similar"][0]["case"], old["case"])
            self.assertEqual(current["status"], "awaiting_triage")
            model.assert_not_called()
        self.input.write_text("文字已损坏")
        def semantic(request, response, *, images):
            self.assertFalse(images)
            save(response, dict(matches=[dict(candidate="0", reason="同样的文字编码错误")]))
        with patch("benny_watch.worker", side_effect=semantic):
            match = self.call("start", "--input", self.input, "--semantic")
            self.assertEqual(match["similar"][0]["reason"], "同样的文字编码错误")
            self.assertEqual(match["status"], "awaiting_triage")

    def test_real_cli_bom_fix_replay_and_tampered_evidence(self):
        def cli(*args):
            run = subprocess.run([sys.executable, "-IB", ROOT / "tools/benny_feedback.py", *args],
                                 capture_output=True, text=True, timeout=60)
            if run.returncode and any(msg in run.stderr for msg in (
                    "sandbox_apply: Operation not permitted", "requires bubblewrap",
                    "bwrap: Creating new namespace failed", "bwrap: No permissions to create")):
                self.skipTest(run.stderr)
            self.assertEqual(run.returncode, 0, run.stderr)
            return json.loads(run.stdout)
        self.input.write_text("输入 Excel 导出的 UTF-8 BOM CSV 报 KeyError，应保留任务结果")
        value = cli("start", "--input", self.input, "--out", self.tmp / "cases")
        folder = Path(value["case"])
        normal = "job,attempt,status\nA,1,ok\n"
        path = "experiments/prototype-feedback/v2.py"
        for stage, answer in [
            ("triage", dict(kind="bug", gate="open", area=path, reason="header with BOM",
                            stdin="\ufeff"+normal, wrong_signal="KeyError", expected_stdout=normal,
                            control_stdin=normal)),
            ("repair", dict(decision="repair", cause="BOM in first header", evidence="job absent",
                            edits=[dict(path=path, old="import csv", new="import csv\nfrom itertools import chain"),
                                   dict(path=path, old="csv.DictReader(sys.stdin)",
                                        new='csv.DictReader(chain([sys.stdin.readline().removeprefix("\\ufeff")], sys.stdin))')])),
            ("review", dict(decision="approve", evidence="exact output", risk="CSV scope only")),
        ]:
            self.assertEqual(value["status"], "awaiting_"+stage)
            save(Path(value["response"]), answer)
            value = cli("continue", folder)
        self.assertEqual(value["status"], "ready_for_review")
        self.assertEqual(read(folder / "replayed.json")["proof"], value["proof"])
        self.assertTrue(all("KeyError" in r["stderr"] for r in read(folder / "before.json")["symptom"]))
        self.assertEqual([r["stdout"] for r in read(folder / "after.json")["symptom"]], [normal] * 2)
        preview = cli("preview", folder)
        self.assertIn(value["proof"][:16], preview["reply"]["body"])
        self.assertNotIn("KeyError", preview["reply"]["body"])
        (folder / "candidate.patch").write_text("tampered")
        with self.assertRaises(RuntimeError):
            self.call("preview", folder)


class GitHubTests(Commands):
    def setUp(self):
        super().setUp()
        self.issue = dict(number=8, id=30, html_url=URL, user=dict(login="reporter", id=4),
                          state="open", title="导出 CSV 乱码", body="private report")
        self.comments, self.posts = [], []
        self.login = "helper"
        self.actor = 52
        self.enterContext(patch("benny_case.fetch_issue", side_effect=self.snapshot))
        self.enterContext(patch("benny_feedback_reply.github", side_effect=self.api))
        git = feedback.case.git
        self.enterContext(patch("benny_case.git", side_effect=lambda repo, *args:
            f"https://github.com/{REPO}.git" if args[:2] == ("remote", "get-url") else git(repo, *args)))

    def snapshot(self, repo, number):
        self.assertEqual((repo, number), (REPO, 8))
        return json.dumps(dict(issue=dict(self.issue, comments=len(self.comments)),
                               comments=self.comments, timeline=[]))

    def api(self, method, path, payload=None):
        if method == "GET":
            if path == "user":
                return dict(login=self.login, id=self.actor)
            if path.startswith(f"repos/{REPO}/issues?"):
                return [dict(number=12, html_url=URL[:-1]+"12", state="closed", title="导出 CSV 乱码")]
            self.assertEqual(path, "repos/"+REPO)
            return dict(id=31, full_name=REPO, html_url="https://github.com/"+REPO)
        self.assertEqual((method, path), ("POST", f"repos/{REPO}/issues/8/comments"))
        self.posts.append(payload)
        comment = dict(id=7, html_url=URL+"#issuecomment-7", issue_url=API,
                       user=dict(login=self.login, id=self.actor), body=payload["body"])
        self.comments.append(comment)
        return comment

    def question(self):
        start = self.call("start", "--issue", "8", "--media", self.picture, "--github-history")
        self.assertEqual(start["similar"][0]["status"], "closed")
        value = self.answer(start, MISSING)
        self.folder = value["case"]
        self.assertFalse(self.posts)
        self.assertEqual(value["reply"]["target"], REPO+"#8")
        self.preview = self.call("preview", self.folder)["reply"]
        self.assertFalse(self.posts)

    def send(self, *, login="helper", target=REPO+"#8", approval=None):
        return self.call("send", self.folder, "--target", target, "--as-login", login,
                         "--approve", approval or self.preview["approval"])

    def test_wrong_destination_account_or_changed_issue_blocks_delivery(self):
        self.question()
        for invalid in [dict(login="else"), dict(target=REPO+"#9"), dict(approval="wrong")]:
            with self.assertRaises(ValueError):
                self.send(**invalid)
        self.issue["id"] += 1
        with self.assertRaises(ValueError):
            self.send()
        self.issue["id"] -= 1
        self.actor += 1
        with self.assertRaises(ValueError):
            self.send()
        self.actor -= 1
        self.issue["assignee"] = {"login": "owner"}
        with self.assertRaises(ValueError):
            self.send()
        self.assertFalse(self.posts)

    def test_send_once_no_raw_data_and_resume_in_the_same_issue(self):
        self.question()
        self.assertEqual(self.send()["status"], "sent")
        self.assertEqual(self.send()["status"], "already_sent")
        self.assertEqual(self.posts, [{"body": self.preview["body"]}])
        for secret in ("secret999", "private", "附件", str(self.tmp), "reporter"):
            self.assertNotIn(secret, self.posts[0]["body"])
        self.assertEqual(self.call("reply", self.folder, "--refresh")["status"], "awaiting_reply")
        with self.assertRaises(ValueError):
            self.call("reply", self.folder, "--input", self.input)
        self.comments.append(dict(user=self.issue["user"], body="应显示中文"))
        item = self.call("reply", self.folder, "--refresh")
        self.assertNotEqual(item["case"], self.folder)
        report = read(Path(item["request"]))["data"]["report"]
        self.assertIn("应显示中文", report["text"])
        self.assertEqual(report["source"], URL)
        self.assertTrue(item["media"])

    def test_lost_response_blocks_blind_retry(self):
        self.question()
        def lose(method, *args):
            if method == "POST":
                raise subprocess.TimeoutExpired("gh", 30)
            return self.api(method, *args)
        with patch("benny_feedback_reply.github", side_effect=lose):
            with self.assertRaises(subprocess.TimeoutExpired):
                self.send()
        with self.assertRaises(RuntimeError):
            self.send()
        self.assertFalse(self.posts)

    def test_performance_response_matches_paired_measurement(self):
        config = read(ROOT / "examples/feedback/node/project.json")
        config["performance"] = dict(samples=3, min_baseline_ms=120, max_after_ms=100,
                                     min_speedup=2, max_control_ratio=1.5)
        path = self.tmp / "perf.json"
        save(path, config)
        plan = dict(kind="performance", gate="open", reason="slow calculation", area=config["entry"],
                    stdin="2", control_stdin="4", wrong_signal="", expected_stdout="$14\n")
        proposal = dict(decision="repair", cause="private", evidence="synthetic timing fixture",
                        edits=[dict(path=config["entry"], old="7 * Number(quantity[0])",
                                    new="Number(quantity[0]) * 7")])
        review = dict(decision="approve", evidence="synthetic", risk="private")

        def sample(project, plan, *versions):
            observation = dict(exit=0, stdout="$14\n", stderr="")
            return [dict(stable=True, symptom=observation, control=dict(observation, stdout="$28\n"),
                         suite=dict(observation, stdout="OK\n"),
                         timing=dict(symptom_ms=[ms] * 3, control_ms=[20] * 3,
                                     symptom_median_ms=ms, control_median_ms=20))
                    for ms in (300, 70)[:len(versions)]]

        with patch("benny_performance.sample", side_effect=sample):
            value = self.call("start", "--issue", "8", "--map", path)
            for response in (plan, proposal, review):
                value = self.answer(value, response)
            self.assertEqual(value["status"], "ready_for_review")
            self.folder = value["case"]
            self.preview = self.call("preview", self.folder)["reply"]
            body = self.preview["body"]
            self.assertEqual(value["reply"]["body"], body)
            self.assertIn("3 次", body)
            self.assertIn("中位数", body)
            self.assertNotIn("两次", body)
            self.assertNotIn("private", body)
            self.assertEqual(self.send()["status"], "sent")
            self.assertEqual(self.posts, [{"body": body}])


if __name__ == "__main__":
    unittest.main()
