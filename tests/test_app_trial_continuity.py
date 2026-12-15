"""Check the same behavior across different navigation paths, using synthetic data only."""
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_app_trial as fixture
from app_trial import check_pair, load_manifest, prepare, validate

ROUTE = dict(op="navigate", original=["#story"], candidate=["#catalog", "#story"])
STEPS = [
    dict(op="click", selector="#demo"),
    dict(op="visible", selector="#signed-in", check="session"),
    dict(op="capture", selector="#queue", name="queue"),
    dict(op="capture", selector="#progress", name="position", field="value"),
    ROUTE,
    dict(op="text", selector="#title", value="Interview", check="story"),
    dict(op="same", selector="#queue", name="queue", check="queue"),
    dict(op="advanced", selector="#progress", name="position", check="playing"),
    dict(op="click", selector="#pause"),
    dict(op="capture", selector="#progress", name="frozen", field="value"),
    dict(op="click", selector="#back"),
    dict(op="same", selector="#progress", name="frozen", check="paused"),
]
PAGE = """<!doctype html>
<button id="demo" onclick="document.querySelector('main').hidden=false">Demo session</button>
<main id="signed-in" hidden>
  <p id="queue">private-fixture-A</p><progress id="progress" max="10000" value="10"></progress>
  <button id="pause" onclick="clearInterval(player)">Pause</button>
  <button id="catalog" onclick="document.querySelector('#story').hidden=false">Catalog</button>
  <button id="story" onclick="readStory()">Story</button>
  <button id="back" onclick="document.querySelector('#title').textContent='Album'">Back</button>
  <p id="title">Album</p>
</main>
<script>
const player = setInterval(()=>document.querySelector('#progress').value++, 80);
function readStory() {
  document.querySelector('#title').textContent='Interview';
  document.querySelector('#queue').textContent='private-fixture-B';
}
</script>
"""


class Continuity(unittest.TestCase):
    def test_named_scenarios_and_capture_rules(self):
        validate(dict(entry=".", steps=STEPS))
        for invalid in [
            [dict(op="same", name="unknown", selector="#a")],
            [dict(op="click", check="dummy", selector="#a")],
            [STEPS[1], STEPS[1]],
            [STEPS[2], STEPS[2]],
            [dict(STEPS[2], field="outerHTML")],
            [dict(ROUTE, candidate=[])],
            [dict(ROUTE, original=["#a"] * 41)],
        ]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate(dict(entry=".", steps=invalid))

    def compare(self, old, new):
        pair = fixture.TrialTests()
        self.addCleanup(pair.doCleanups)
        pair.setUp()
        manifest = pair.prepare()
        manifest["plan"]["steps"] = [dict(op="text", selector="#a", value="A", check="goal")]
        with patch("app_trial.runtime", side_effect=[old, new]):
            return check_pair(pair.pair, manifest, pair.home / "proof")

    def test_fixed_and_common_errors_are_independent(self):
        issue = dict(kind="resource", message="missing-font")
        old = dict(status="failed", discoveries=[], checks={"goal": False},
                   findings=[issue, dict(kind="text", message="wrong")])
        new = dict(status="failed", discoveries=[], checks={"goal": True}, findings=[issue])
        report = self.compare(old, new)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["checks"], {"goal": "fixed"})
        self.assertEqual(report["findings"]["candidate_only"], [])
        self.assertEqual(len(report["findings"]["both"]), 1)
        new["findings"] = [issue, dict(kind="alert", message="different fault")]
        self.assertEqual(len(self.compare(old, new)["findings"]["candidate_only"]), 1)

    def test_blocked_missing_and_reversed_results_do_not_imply_fix(self):
        ok = dict(status="passed", discoveries=[], checks={"goal": True}, findings=[])
        bad = dict(status="failed", discoveries=[], checks={"goal": False},
                   findings=[dict(kind="text", message="wrong")])
        for old, new, state in [
            (ok, bad, "regressed"), (bad, bad, "unresolved"), (ok, ok, "preserved"),
            (bad, ValueError("no window"), "unverified"), (dict(bad, checks={}), ok, "unverified"),
            (dict(bad, discoveries=["lost"]), ok.copy(), "unverified")
        ]:
            with self.subTest(state=state):
                self.assertEqual(self.compare(old, new)["checks"]["goal"], state)

    @unittest.skipUnless(os.environ.get("PSTACK_ELECTRON") and os.environ.get("DESKTOP_QA") == "1",
                         "Requires a local Electron runtime")
    def test_synthetic_session_across_real_electron_views(self):
        pair = fixture.TrialTests()
        self.addCleanup(pair.doCleanups)
        pair.setUp()
        page = pair.repo / "index.html"
        page.write_text(PAGE.replace('<button id="catalog"', '<button hidden id="catalog"'))
        pair.git("commit", "-qam", "old route")
        pair.args.base = pair.git("rev-parse", "HEAD")
        page.write_text(PAGE.replace('<button id="story"', '<button hidden id="story"')
                            .replace("private-fixture-B", "private-fixture-A"))
        pair.git("commit", "-qam", "new route")
        pair.args.patch, pair.args.candidate = None, pair.git("rev-parse", "HEAD")
        pair.args.map.write_text(json.dumps(dict(entry="main.cjs", steps=STEPS)))
        self.assertEqual(prepare(pair.args)["status"], "prepared")
        out = pair.home / "proof"
        report = check_pair(pair.pair, load_manifest(pair.pair), out)
        self.assertEqual(report["transition"], "failed → passed", report)
        self.assertEqual(report["checks"], dict(session="preserved", story="preserved", queue="fixed",
                                               playing="preserved", paused="preserved"))
        for filename in out.rglob("*.json"):
            self.assertNotIn("private-fixture-", filename.read_text())


if __name__ == "__main__":
    unittest.main()
