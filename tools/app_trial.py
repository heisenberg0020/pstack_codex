"""Build two pinned application copies, open either, or exercise both in Electron."""
import argparse
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import project_qa as qa
from benny_browser import media_manifest
from lead_pr import _save

SIDES = ("original", "candidate")
DRIVER = HERE / "desktop_qa.cjs"
ASSERTIONS = {"visible", "text", "excludes", "count", "same", "advanced"}
CHECK_STATES = {(False, True): "fixed", (True, True): "preserved",
                (True, False): "regressed", (False, False): "unresolved"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(path):
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def load_manifest(root):
    path = root / "trial.json"
    require(digest(path) == (root / "trial.sha256").read_text().strip(), "Trial metadata changed")
    manifest = json.loads(path.read_bytes(), object_pairs_hook=qa.unique_fields)
    validate(manifest["plan"])
    if "patch_sha256" in manifest:
        require(digest(root / "change.patch") == manifest["patch_sha256"], "Patch changed")
    return manifest


def tree(root, links=False):
    """Bind files, executable bits and internal dependency links; never follow a fixture link."""
    result = sha256()
    for file in sorted(root.rglob("*")):
        if file.is_symlink():
            require(links and not file.readlink().is_absolute() and file.resolve().is_relative_to(root),
                    f"External or unsupported link: {file.name}")
            content = "link:" + str(file.readlink())
        elif file.is_dir():
            continue
        else:
            require(file.is_file(), "Only regular files supported")
            content = digest(file)
        key = [file.relative_to(root).as_posix(), file.lstat().st_mode & 0o111, content]
        result.update(json.dumps(key).encode())
    return result.hexdigest()


def valid_id(name):
    return isinstance(name, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,79}", name)


def locator(text):
    require(isinstance(text, str) and text.strip() and len(text) <= 500, "Invalid locator")


def validate(plan):
    qa.fields(plan, "entry", "node_modules commands profile_env fixture_entry steps explore timeout_s")
    for key in ("node_modules", "fixture_entry"):
        require(type(plan.get(key, False)) is bool, "Expected a boolean flag")
    path = Path(plan["entry"])
    require(not path.is_absolute() and ".." not in path.parts and bool(plan["entry"]), "Invalid entry")
    if "profile_env" in plan:
        name = plan["profile_env"]
        require(name.isidentifier() and name.isupper() and name.endswith(("_DATA_DIR", "_PROFILE_DIR")),
                "Expected an application-specific data variable")
    qa.number(plan.get("timeout_s", 120), 5, 900)
    if "commands" in plan:
        qa.validate(dict(commands=plan["commands"]))
    steps = plan.get("steps", [])
    require(type(steps) is list and len(steps) <= 40, "Too many desktop steps")
    captures, checks = {}, set()
    counts = dict.fromkeys(SIDES, len(steps))
    for step in steps:
        require(isinstance(step, dict) and isinstance(step.get("op"), str), "Invalid step")
        op = step["op"]
        if op == "navigate":
            qa.fields(step, "op original candidate")
            for side in SIDES:
                path = step[side]
                require(isinstance(path, list) and path, "Missing navigation path")
                counts[side] += len(path) - 1
                require(counts[side] <= 40, "Too many desktop actions")
                for selector in path:
                    locator(selector)
            continue
        require(op in ASSERTIONS or op in ("click", "fill", "press", "capture"), "Invalid step")
        if op in ("capture", "same", "advanced"):
            qa.fields(step, "op selector name", "label field" if op == "capture" else "label check")
            name = step["name"]
            require(valid_id(name), "Invalid capture id")
            if op == "capture":
                field = step.get("field", "text")
                require(field in ("text", "value", "paused", "currentTime"), "Invalid capture field")
                require(name not in captures, "Duplicate capture")
                captures[name] = field
            else:
                require(name in captures, "Capture required before comparison")
                require(op != "advanced" or captures[name] != "paused", "Expected numeric progress")
        else:
            qa.fields(step, "op selector", "value label ready check")
        locator(step["selector"])
        if "label" in step:
            locator(step["label"])
        if "check" in step:
            key = step["check"]
            require(op in ASSERTIONS and valid_id(key) and key not in checks, "Invalid or duplicate check")
            checks.add(key)
        if op == "count":
            require("value" in step, "Expected a count")
            qa.number(step["value"], 0, 500)
        elif op in ("fill", "press", "text", "excludes"):
            require(isinstance(step.get("value"), str) and len(step["value"]) <= 2048, "Invalid step value")
            require(op == "fill" or step["value"].strip(), "Expected nonempty test value")
        if op == "excludes":
            require(isinstance(step.get("ready"), str) and step["ready"].strip(),
                    "Provide a visible content marker before testing for absent text")
        elif "ready" in step:
            raise ValueError("Only excludes accepts ready")
    if "explore" in plan:
        spec = plan["explore"]
        qa.fields(spec, "scope limit", "error_text")
        require(isinstance(spec["scope"], str) and 0 < len(spec["scope"].strip()) <= 500, "Invalid scope")
        qa.number(spec["limit"], 1, 30)
        if "error_text" in spec:
            require(isinstance(spec["error_text"], str) and spec["error_text"].strip(), "Missing error marker")


def environment(tmp, spec, side):
    for name in ("home", "profile", "temp"):
        (tmp / name).mkdir()
    home = str(tmp / "home")
    env = dict(PATH=os.environ["PATH"], HOME=home, CFFIXED_USER_HOME=home,
               TMPDIR=str(tmp / "temp") + "/", XDG_CONFIG_HOME=home, XDG_CACHE_HOME=home,
               LANG="en_US.UTF-8", npm_config_offline="true", NEXT_TELEMETRY_DISABLED="1",
               PSTACK_SIDE=side, PSTACK_FIXTURE=str(tmp / "fixture"), PSTACK_PROFILE=str(tmp / "profile"))
    display = os.environ.get("DISPLAY", "")
    if sys.platform == "linux" and re.fullmatch(r":[0-9]+(?:\.[0-9]+)?", display):
        env["DISPLAY"] = display
    if "profile_env" in spec:
        env[spec["profile_env"]] = env["PSTACK_PROFILE"]
    return env


def prepare(args):
    repo, out = args.repo.resolve(strict=True), args.out.resolve()
    require(not out.is_relative_to(repo), "Keep trials outside the source repository")
    plan = json.loads(args.map.read_bytes(), object_pairs_hook=qa.unique_fields)
    validate(plan)
    fixture = args.fixture.resolve(strict=True) if args.fixture else None
    if fixture:
        require(fixture.is_dir() and not out.is_relative_to(fixture), "Expected a separate fixture directory")
    require(not plan.get("fixture_entry") or fixture, "Missing fixture")
    before = tree(fixture) if fixture else sha256().hexdigest()
    patch = args.patch.read_bytes() if args.patch else None
    if patch is not None:
        require(0 < len(patch) <= 4_000_000, "Empty or oversized patch")
    out.mkdir(mode=0o700, parents=True)
    manifest = dict(plan=plan, fixture=before, sides={})
    if "PSTACK_ELECTRON" in os.environ:
        binary = Path(os.environ["PSTACK_ELECTRON"]).resolve(strict=True)
        require(binary.is_file() and os.access(binary, os.X_OK), "Electron binary unavailable")
        manifest["electron"] = dict(path=str(binary), sha256=digest(binary))
    else:
        require(plan.get("node_modules"), "Set PSTACK_ELECTRON or use a project with Electron installed")
    if patch is not None:
        (out / "change.patch").write_bytes(patch)
        manifest["patch_sha256"] = sha256(patch).hexdigest()
    for side in SIDES:
        root = out / side
        root.mkdir()
        commit = args.candidate if side == "candidate" and not patch else args.base
        record = manifest["sides"][side] = {}
        cwd = qa.snapshot(repo, commit, {}, root, record)
        (root / "source.tar").unlink()
        if patch and side == "candidate":
            subprocess.run(["git", "apply", "--no-index", "--whitespace=error", "-"], input=patch,
                           cwd=cwd, check=True, timeout=30)
            tree(cwd)
        if plan.get("node_modules"):
            for lock in ("package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock"):
                if (cwd / lock).exists() or (repo / lock).exists():
                    require((cwd / lock).is_file() and digest(cwd / lock) == digest(repo / lock),
                            "Preinstalled dependencies require the same manifest and lock")
            deps = repo / "node_modules"
            require(deps.resolve() == deps and deps.is_dir(), "Missing local node_modules")
            copied = shutil.copytree(deps, cwd / "node_modules", symlinks=True)
            record["dependencies"] = tree(copied, links=True)
            require(record["dependencies"] == manifest["sides"]["original"]["dependencies"],
                    "Dependencies changed between builds")
        if fixture:
            shutil.copytree(fixture, root / "fixture", symlinks=True)
        else:
            (root / "fixture").mkdir()
        with TemporaryDirectory() as scratch:
            env = environment(Path(scratch), plan, side)
            env["PSTACK_FIXTURE"] = str(root / "fixture")
            for index, command in enumerate(plan.get("commands", [])):
                with qa.process(command, cwd, env, out / f"{side}-{index}.log", project=True) as job:
                    require(job.wait(timeout=plan.get("timeout_s", 120)) == 0, f"{side} build failed")
        require(tree(root / "fixture") == before, "Fixture changed")
        entry = root / ("fixture" if plan.get("fixture_entry") else "source") / plan["entry"]
        require(entry.exists(), "Missing application entry")
        if "electron" not in manifest:
            require(os.access(local_electron(cwd), os.X_OK), "Missing Electron in local dependencies")
        record["tree"] = tree(root, links=True)
    _save(out / "trial.json", manifest)
    (out / "trial.sha256").write_text(digest(out / "trial.json") + "\n")
    for side in SIDES:
        command = [sys.executable, "-IB", str(Path(__file__).resolve()), "open", "--trial", str(out), "--side", side]
        shortcut = out / (side + ".command")
        shortcut.write_text("#!/bin/sh\nexec " + shlex.join(command) + "\n")
        shortcut.chmod(0o700)
    return dict(status="prepared", trial=str(out), **manifest)


def local_electron(cwd):
    return cwd / "node_modules/electron/dist" / (
        "Electron.app/Contents/MacOS/Electron" if sys.platform == "darwin" else "electron")


def runtime(trial, manifest, side, evidence=None):
    root = trial / side
    spec = manifest["plan"]
    record = manifest["sides"][side]
    with TemporaryDirectory(prefix="pst-") as folder:
        tmp = Path(folder).resolve()
        for name in ("source", "fixture"):
            shutil.copytree(root / name, tmp / name, symlinks=True)
        require(tree(tmp, links=True) == record["tree"], "Trial copy changed, prepare a new pair")
        cwd = tmp / "source"
        env = environment(tmp, spec, side)
        entry = (tmp / "fixture" if spec.get("fixture_entry") else cwd) / spec["entry"]
        if "electron" in manifest:
            exe = manifest["electron"]["path"]
            require(digest(Path(exe)) == manifest["electron"]["sha256"], "Electron executable changed")
        else:
            exe = str(local_electron(cwd))
        flags = ["--user-data-dir=" + env["PSTACK_PROFILE"], "--use-mock-keychain", "--disable-sync",
                 "--disable-background-networking", "--proxy-server=http://127.0.0.1:1",
                 "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost", str(entry)]
        if not evidence:
            return subprocess.call([exe, *flags], cwd=cwd, env=env)
        require(spec.get("steps") or "explore" in spec, "No desktop operations configured")
        evidence.mkdir()
        payload = tmp / "driver.json"
        _save(payload, dict(spec=spec, cwd=str(cwd), env=env, exe=exe, args=flags, out=str(evidence)))
        driver_env = {k: os.environ[k] for k in ("PATH", "HOME", "BENNY_PLAYWRIGHT_MODULE",
                                                "NODE_PATH", "PLAYWRIGHT_BROWSERS_PATH") if k in os.environ}
        driver_env["TMPDIR"] = str(tmp / "temp")
        with qa.process(["node", DRIVER, payload], tmp, driver_env, evidence / "driver.log") as child:
            code = child.wait(timeout=spec.get("timeout_s", 120))
        result = json.loads((evidence / "desktop.json").read_bytes())
        require(code in (0, 1) and bool(code) == bool(result["findings"]), "Incomplete application check")
        media = media_manifest(evidence)
        for image in evidence.glob("*.png"):
            media[image.name] = digest(image)
        return dict(status="failed" if code else "passed", **result, media=media,
                    tree=record["tree"], commit=record["commit"])


def coverage(results):
    original, candidate = (results[s] for s in SIDES)
    if original["status"] == "blocked" or candidate["status"] == "blocked":
        return
    path = original["discoveries"]
    if path != candidate["discoveries"][:len(path)]:
        candidate.update(status="blocked", reason="Original exploration path was not reproduced")


def check_pair(trial, manifest, out):
    out = out.resolve()
    require(not out.is_relative_to(trial), "Keep evidence outside the pair")
    out.mkdir(mode=0o700, parents=True)
    results = {}
    for side in SIDES:
        try:
            results[side] = runtime(trial, manifest, side, out / side)
        except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
            results[side] = dict(status="blocked", reason=str(error))
    coverage(results)
    states = [results[s]["status"] for s in SIDES]
    status = "blocked" if "blocked" in states else states[-1]
    checks = {}
    for step in manifest["plan"].get("steps", []):
        if "check" not in step:
            continue
        key = step["check"]
        values = tuple(results[s].get("checks", {}).get(key) for s in SIDES)
        complete = "blocked" not in states and all(type(v) is bool for v in values)
        checks[key] = CHECK_STATES[values] if complete else "unverified"
    if "unverified" in checks.values() and status == "passed":
        status = "blocked"
    report = dict(status=status, sides=results, checks=checks,
                  transition=" → ".join(states), trial=digest(trial / "trial.json"))
    if all("findings" in results[s] for s in SIDES):
        old, new = ({(f["kind"], f["message"]) for f in results[s]["findings"]} for s in SIDES)
        report["findings"] = dict(original_only=sorted(old-new), candidate_only=sorted(new-old),
                                  both=sorted(old & new))
    _save(out / "report.json", report)
    return report


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    prepare_cmd = commands.add_parser("prepare")
    for option in ("repo", "map", "out"):
        prepare_cmd.add_argument("--" + option, type=Path, required=True)
    prepare_cmd.add_argument("--base", required=True)
    candidate = prepare_cmd.add_mutually_exclusive_group(required=True)
    candidate.add_argument("--candidate")
    candidate.add_argument("--patch", type=Path)
    prepare_cmd.add_argument("--fixture", type=Path)
    for name in ("open", "check"):
        sub = commands.add_parser(name)
        sub.add_argument("--trial", type=Path, required=True)
        if name == "open":
            sub.add_argument("--side", choices=SIDES, required=True)
        else:
            sub.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "prepare":
        report = prepare(args)
    else:
        trial = args.trial.resolve(strict=True)
        manifest = load_manifest(trial)
        if args.action == "open":
            return runtime(trial, manifest, args.side)
        report = check_pair(trial, manifest, args.out)
    print(json.dumps(report, ensure_ascii=False))
    return {"blocked": 2, "failed": 1}.get(report["status"], 0)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyError, TypeError, ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"Trial blocked: {exc}")
