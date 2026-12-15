"""Pinned dual launches, proof of isolation and a live Electron failure-to-pass exercise."""
from argparse import Namespace
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import app_trial as trial

APP = """const {app, BrowserWindow} = require('electron');
const fs = require('fs');
app.whenReady().then(() => {
  const copy = process.env.PSTACK_FIXTURE + '/seed.txt';
  const clean = fs.readFileSync(copy,'utf8') === '7';
  fs.writeFileSync(copy,'changed');
  const win = new BrowserWindow({width:720, height:440});
  win.loadFile('index.html', {query:{clean:String(clean)}});
});
app.on('window-all-closed', () => app.quit());
"""
PAGE = """<!doctype html><html><body>
<p id="result">initial</p>
<input id="qty" value="1"><button id="update">Update</button>
<section><button id="open">More</button><button id="remove">Delete</button>
<button id="detail" hidden>Details</button></section>
<div role="alert"></div>
<script>
const q=document.querySelector('#qty');
document.querySelector('#update').onclick=()=>document.querySelector('#result').textContent=
  new URLSearchParams(location.search).get('clean')==='true' ? '$'+String(Number(q.value[0])*7) : 'dirty';
document.querySelector('#open').onclick=()=>document.querySelector('#detail').hidden=false;
document.querySelector('#remove').onclick=()=>{throw Error('unsafe action')};
document.querySelector('#detail').onclick=()=>document.querySelector('[role=alert]').textContent=
  document.querySelector('#result').textContent==='$84'?'':'Total is wrong';
</script></body></html>
"""


class TrialTests(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(["git", "-c", "core.hooksPath=/dev/null", "-c", "user.name=QA",
                                        "-c", "user.email=qa@example.test", "-c", "commit.gpgsign=false", *args],
                                       cwd=self.repo, stderr=subprocess.PIPE).decode().strip()

    def setUp(self):
        home = self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.repo, self.pair = home / "repo", home / "pair"
        self.repo.mkdir()
        self.git("init", "--template=")
        (self.repo / "main.cjs").write_text(APP)
        page = self.repo / "index.html"
        page.write_text(PAGE)
        self.git("add", ".")
        self.git("commit", "-qm", "initial")
        base = self.git("rev-parse", "HEAD")
        page.write_text(PAGE.replace("q.value[0]", "q.value"))
        change = home / "diff.patch"
        change.write_text(self.git("diff", "--no-color") + "\n")
        self.git("commit", "-qam", "fixed")
        self.after = self.git("rev-parse", "HEAD")
        page.write_text("uncommitted changes")
        seed = home / "fixtures"
        seed.mkdir()
        (seed / "seed.txt").write_text("7")
        spec = dict(entry="main.cjs", steps=[
            dict(op="fill", selector="#qty", value="12"),
            dict(op="click", selector="#update"),
            dict(op="excludes", selector="#result", value="7", ready="$")],
            explore=dict(scope="section button", limit=4))
        config = home / "trial-map.json"
        config.write_text(json.dumps(spec))
        self.args = Namespace(repo=self.repo, base=base, patch=change, candidate=None,
                              fixture=seed, map=config, out=self.pair)

    def prepare(self):
        with patch.dict(os.environ, PSTACK_ELECTRON=sys.executable):
            trial.prepare(self.args)
        return trial.load_manifest(self.args.out)

    def test_patch_and_two_commits_match_without_copying_dirty_state(self):
        pair = self.prepare()
        self.args.patch, self.args.candidate, self.args.out = None, self.after, self.home / "commits"
        other = self.prepare()
        for side in trial.SIDES:
            self.assertTrue(os.access(self.pair / (side + ".command"), os.X_OK))
            self.assertEqual(pair["sides"][side]["tree"], other["sides"][side]["tree"])
        self.assertNotEqual(pair["sides"]["original"]["tree"], pair["sides"]["candidate"]["tree"])
        self.assertEqual((self.repo / "index.html").read_text(), "uncommitted changes")

    def test_fresh_profiles_and_sources_per_launch(self):
        manifest = self.prepare()
        homes = []
        def opened(cmd, cwd, env):
            homes.append(env["HOME"])
            self.assertEqual((Path(env["PSTACK_FIXTURE"]) / "seed.txt").read_text(), "7")
            self.assertFalse((cwd / "touched").exists())
            (cwd / "touched").touch()
            self.assertNotIn("GITHUB_TOKEN", env)
            return 0
        with patch("app_trial.subprocess.call", side_effect=opened):
            for side in ("original", "candidate", "original"):
                self.assertEqual(trial.runtime(self.pair, manifest, side), 0)
        self.assertEqual(len(set(homes)), 3)
        self.assertTrue(all(not Path(home).exists() for home in homes))

    def test_tampering_refuses_launch(self):
        manifest = self.prepare()
        (self.pair / "candidate/fixture/seed.txt").write_text("8")
        with self.assertRaisesRegex(ValueError, "copy changed"):
            trial.runtime(self.pair, manifest, "candidate")
        (self.pair / "change.patch").write_text("")
        with self.assertRaisesRegex(ValueError, "Patch changed"):
            trial.load_manifest(self.pair)
        (self.pair / "trial.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "metadata changed"):
            trial.load_manifest(self.pair)

    def test_link_and_unsafe_paths_rejected(self):
        with self.assertRaises(ValueError):
            trial.validate(dict(entry=".", steps=[dict(op="excludes", selector=".list", value="wrong")]))
        with self.assertRaises(ValueError):
            trial.validate(dict(entry="../outside"))
        with self.assertRaises(ValueError):
            trial.validate(dict(entry=".", explore=dict(scope="button", limit=31)))
        (self.args.fixture / "link").symlink_to(self.repo)
        with self.assertRaises(ValueError):
            self.prepare()

    def test_hiding_a_broken_control_does_not_prove_a_fix(self):
        for visited in (["More"], ["Details", "More"]):
            results = dict(original=dict(status="failed", discoveries=["More", "Details"]),
                           candidate=dict(status="passed", discoveries=visited))
            trial.coverage(results)
            self.assertEqual(results["candidate"]["status"], "blocked")

    @unittest.skipUnless(os.environ.get("PSTACK_ELECTRON") and os.environ.get("DESKTOP_QA") == "1",
                         "Set DESKTOP_QA=1 with a local PSTACK_ELECTRON executable")
    def test_real_window_recording_and_exploration(self):
        trial.prepare(self.args)
        out = self.home / "proof"
        report = trial.check_pair(self.pair, trial.load_manifest(self.pair), out)
        self.assertEqual(report["transition"], "failed → passed", report)
        self.assertEqual({f["kind"] for f in report["sides"]["original"]["findings"]}, {"excludes", "alert"})
        for name, side in report["sides"].items():
            self.assertEqual(side["discoveries"], ["More", "Details"])
            self.assertIn("Delete", side["skipped"])
            self.assertEqual(side["media"]["video.webm"], trial.digest(out / name / "video.webm"))
            self.assertEqual((self.pair / name / "fixture/seed.txt").read_text(), "7")


if __name__ == "__main__":
    unittest.main()
