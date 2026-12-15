"""Play a locally generated silent track. Changing views must not pause or restart it."""
import json
import os
from pathlib import Path
import sys
import unittest
import wave

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_app_trial as fixture
from app_trial import prepare, check_pair, load_manifest

PLAYER = """<!doctype html><audio id="player" src="./tone.wav"></audio>
<button onclick="player.play()" id="play">Play</button>
<button onclick="player.pause()" id="pause">Pause</button>
<button onclick="player.pause();document.querySelector('h1').hidden=false" id="next">Next</button>
<h1 hidden>Album</h1>
"""


@unittest.skipUnless(os.environ.get("PSTACK_ELECTRON") and os.environ.get("DESKTOP_QA") == "1",
                     "Requires a local Electron runtime")
class Audio(unittest.TestCase):
    def test_audio_clock_advances_after_navigation_and_holds_when_paused(self):
        pair = fixture.TrialTests()
        self.addCleanup(pair.doCleanups)
        pair.setUp()
        with wave.open(str(pair.repo / "tone.wav"), "wb") as track:
            track.setparams((1, 2, 8000, 0, "NONE", "none"))
            track.writeframes(bytes(16_000 * 30))
        page = pair.repo / "index.html"
        page.write_text(PLAYER)
        pair.git("add", ".")
        pair.git("commit", "-qm", "pause on navigation")
        pair.args.base = pair.git("rev-parse", "HEAD")
        page.write_text(PLAYER.replace("player.pause();document", "document"))
        pair.git("commit", "-qam", "preserve playback")
        pair.args.patch, pair.args.candidate = None, pair.git("rev-parse", "HEAD")
        steps = [
            dict(op="click", selector="#play"),
            dict(op="capture", selector="audio", name="clock", field="currentTime"),
            dict(op="capture", selector="audio", name="mode", field="paused"),
            dict(op="click", selector="#next"),
            dict(op="visible", selector="h1", check="opened"),
            dict(op="same", selector="audio", name="mode", check="mode"),
            dict(op="advanced", selector="audio", name="clock", check="playing"),
            dict(op="click", selector="#pause"),
            dict(op="capture", selector="audio", name="still", field="currentTime"),
            dict(op="click", selector="#next"),
            dict(op="same", selector="audio", name="still", check="paused"),
        ]
        pair.args.map.write_text(json.dumps(dict(entry="main.cjs", steps=steps)))
        prepare(pair.args)
        report = check_pair(pair.pair, load_manifest(pair.pair), pair.home / "proof")
        self.assertEqual(report["transition"], "failed → passed", report)
        self.assertEqual(report["checks"], dict(opened="preserved", mode="fixed",
                                               playing="fixed", paused="preserved"), report)


if __name__ == "__main__":
    unittest.main()
