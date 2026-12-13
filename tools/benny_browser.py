"""Operate a static Web application from a trusted map, never from a live profile."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory


def selector(value):
    return isinstance(value, str) and re.fullmatch(r"#[a-zA-Z][\w-]{0,80}", value)


def validate_web(project):
    if (not selector(project["observe"]) or not project["entry"].endswith(".html")
            or not all(p.endswith((".html", ".css", ".js", ".mjs")) for p in project["editable"])
            or len(project["tests"]) > 5 or not all(
                p in project["support"] and p.endswith(".json") for p in project["tests"])):
        raise ValueError("Web driver needs an HTML entry, #id observation and frozen JSON smoke tests")


def actions(value):
    if not isinstance(value, list) or not 1 <= len(value) <= 12:
        raise ValueError("Expected 1–12 UI steps")
    for step in value:
        if not isinstance(step, dict) or not selector(step.get("selector")):
            raise ValueError("UI actions must target an element ID")
        if step.get("op") == "click" and set(step) == {"op", "selector"}:
            continue
        if (step.get("op") != "fill" or set(step) != {"op", "selector", "value"}
                or not isinstance(step["value"], str) or len(step["value"]) > 512):
            raise ValueError("Only click and fill actions are supported")
    return value


def media_manifest(folder):
    items = {}
    for name, header in (("screenshot.png", b"\x89PNG\r\n\x1a\n"), ("video.webm", b"\x1aE\xdf\xa3")):
        path = folder / name
        if (folder.is_symlink() or path.is_symlink() or not path.is_file()
                or not 128 < path.stat().st_size < 50_000_000):
            raise RuntimeError("Missing or invalid Web evidence")
        data = path.read_bytes()
        if not data.startswith(header):
            raise RuntimeError("Incorrect Web evidence format")
        items[name] = sha256(data).hexdigest()
    return items


def observe(files, project, steps, out=None):
    runner = Path(__file__).with_name("benny_web.cjs")
    node = shutil.which("node")
    if not node:
        raise RuntimeError("Web tests require Node.js and Playwright")
    public = {p: data for p, data in files.items() if p not in project["tests"]}
    payload = dict(files=public, entry=project["entry"], steps=steps,
                   observe=project["observe"], out=str(out) if out else None)
    env = {k: os.environ[k] for k in ("HOME", "PATH", "TMPDIR", "NODE_PATH",
                                      "PLAYWRIGHT_BROWSERS_PATH", "BENNY_PLAYWRIGHT_MODULE") if k in os.environ}
    result = subprocess.run([node, runner], input=json.dumps(payload), text=True,
                            capture_output=True, env=env, timeout=30)
    if result.returncode:
        raise RuntimeError("Web driver blocked: " + result.stderr[:600])
    text = json.loads(result.stdout)["text"]
    if not isinstance(text, str) or len(text.encode()) > 16384:
        raise ValueError("Invalid Web observation")
    return {"exit": 0, "stdout": text, "stderr": ""}


def exercise_web(files, project, plan, media):
    steps, control = [actions(json.loads(plan[k])) for k in ("stdin", "control_stdin")]
    if steps == control:
        raise ValueError("Web control duplicates the reported steps")
    tests = []
    for path in project["tests"]:
        spec = json.loads(files[path])
        if set(spec) != {"steps", "expected"} or not isinstance(spec["expected"], str):
            raise ValueError("Invalid Web smoke test")
        tests.append((actions(spec["steps"]), spec["expected"]))
    with TemporaryDirectory(dir=media.parent if media else None) as tmp:
        capture = Path(tmp) / "capture" if media else None
        symptoms = [observe(files, project, steps, capture), observe(files, project, steps)]
        normal = observe(files, project, control)
        outputs = [observe(files, project, s)["stdout"] for s, _ in tests]
        passed = outputs == [expected for _, expected in tests]
        if media:
            media_manifest(capture)
            capture.rename(media)
    return dict(symptom=symptoms, control=normal,
                suite=dict(exit=int(not passed), stdout=json.dumps(outputs), stderr=""))
