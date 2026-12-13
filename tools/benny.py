"""Route one report and replay supported cases in trusted code, without posting."""
import argparse
from difflib import unified_diff
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory

EXPERIMENTS = Path(__file__).resolve().parents[1] / "experiments"
APP = EXPERIMENTS / "prototype-feedback"
BUILDS = {"v1": APP / "v1.py", "v2": APP / "v2.py"}
SIGNATURE = {"case": "attempt-conflict", "observed": "batch_aborts", "expected": "keep_other_jobs"}
NORMAL = "job,attempt,status\nA,1,ok\nB,2,ok\nC,1,failed\nD,1,ok\nE,3,ok\nF,1,ok\nG,2,failed\n"
CORRECT = NORMAL.replace("E,3,ok", "E,3,needs_review")
ABORT = "E, attempt 3: conflicting statuses ['failed', 'ok']\n"
# Archived CLI snapshots in experiments/prototype-feedback/.
V1 = "a9c27f8c4c5d773a3d2ca49183530883e2f0c32b9e7d54ee79e8f53ddc7f325d"
V2 = "7288407288d1c2c15d1dcd247b0530a0d31bdcbff07e44112f0e8d9e0690aef7"
V2_BLOB = "8635617614371dbb0ada599767b80c895c4a5168"


def digest(data):
    return sha256(data).hexdigest()


def encoded(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


def unpack(data):
    """GitHub supplies the origin. A reporter cannot redirect it through the body."""
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    if "issue" not in data:
        source = data.pop("source", "")
        if not isinstance(source, str) or not re.fullmatch(r"local://[a-zA-Z0-9_./-]{1,160}", source):
            raise ValueError("local feedback needs a stable local:// source")
        owner = data.pop("owner", None)
        return source, data, bool(owner)
    issue, repo = data["issue"], data.get("repository")
    if not isinstance(issue, dict) or not isinstance(repo, dict):
        raise ValueError("invalid GitHub issue event")
    name, number = repo.get("full_name"), issue.get("number")
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+", str(name)) or type(number) is not int or number < 1:
        raise ValueError("invalid GitHub issue coordinates")
    source = f"https://github.com/{name}/issues/{number}"
    if issue.get("html_url") != source:
        raise ValueError("issue URL and coordinates disagree")
    if (
        "pull_request" in issue
        or data.get("action") not in {"opened", "edited", "reopened"}
        or issue.get("state") != "open"
        or issue.get("assignee")
        or issue.get("assignees")
        or any(label.get("name") in {"existing-fix", "fix-in-progress"}
               for label in issue.get("labels", []) if isinstance(label, dict))
    ):
        return source, {}, True
    text = str(issue.get("body") or "").strip()
    if text.startswith("```json") and text.endswith("```"):
        text = text[7:-3].strip()
    try:
        body = json.loads(text)
    except (ValueError, RecursionError):
        body = {}
    return source, body if isinstance(body, dict) else {}, False


def run(build, data):
    result = subprocess.run(
        [sys.executable, "-I", "-B", str(build)], input=data, text=True,
        capture_output=True, timeout=10, env={}, cwd=build.parent,
    )
    return {"exit": result.returncode, "stdout": result.stdout, "stderr": result.stderr}


def replay(build, inputs):
    return {
        "normal": run(build, inputs["normal"]),
        "conflict": [run(build, inputs["conflict"]) for _ in range(2)],
    }


def verdict(version, runs):
    for obs in runs.values():
        if obs["normal"] != {"exit": 0, "stdout": NORMAL, "stderr": ""}:
            return "needs_review"
    old = {"exit": 1, "stdout": "", "stderr": ABORT}
    fixed = {"exit": 0, "stdout": CORRECT, "stderr": ""}
    before, after = runs[version]["conflict"], runs["v2"]["conflict"]
    if before == [fixed, fixed]:
        return "not_reproduced"
    if before == [old, old]:
        if after == [fixed, fixed]:
            return "verified_existing_fix"
        if after == [old, old]:
            return "reproduced"
    return "needs_review"


def publish(path, record):
    """A reader sees either one complete verdict or no verdict, even on a race."""
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(record if isinstance(record, bytes) else encoded(record) + b"\n")
            tmp.flush()
            os.link(tmp.name, path)
            return True
        except FileExistsError:
            return False
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def propose(out, key, inputs):
    """Only restore an exact v1 regression, using a known, local v2 blob."""
    if inputs["scripts"] != {"v1": V1, "v2": V1}:
        return None
    env = {"PATH": os.environ.get("PATH", ""), "GIT_NO_LAZY_FETCH": "1",
           "GIT_ALLOW_PROTOCOL": "", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    try:
        good = subprocess.run(
            ["git", "cat-file", "blob", V2_BLOB], cwd=APP, env=env,
            capture_output=True, check=True, timeout=10,
        ).stdout
        old = BUILDS["v2"].read_bytes()
        if digest(good) != V2 or digest(old) != V1 or BUILDS["v2"].is_symlink():
            return None
        target = "experiments/prototype-feedback/v2.py"
        patch = "".join(unified_diff(
            old.decode().splitlines(True), good.decode().splitlines(True),
            "a/" + target, "b/" + target,
        )).encode()
        with TemporaryDirectory() as scratch:
            candidate = Path(scratch) / target
            candidate.parent.mkdir(parents=True)
            candidate.write_bytes(old)
            subprocess.run(["git", "apply", "--no-index", "-"], input=patch, env=env,
                           cwd=scratch, check=True, timeout=10, capture_output=True)
            if candidate.read_bytes() != good:
                return None
            runs = replay(candidate, inputs)
            if verdict("v2", {"v2": runs}) != "not_reproduced":
                return None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    path = out / f"candidate-{key}.patch"
    if not publish(path, patch) and path.read_bytes() != patch:
        return None
    return {"patch": path.name, "sha256": digest(patch), "candidate_sha256": V2, "runs": runs}


def triage(raw, out, allow_proposal):
    source, report, owned = unpack(json.loads(raw))
    result = {"source": source, "input_sha256": digest(raw)}
    if owned:
        return dict(result, status="ignored")
    version = report.get("version")
    if isinstance(version, str) and version in BUILDS:
        result["version"] = version
    missing = sorted(k for k in (*SIGNATURE, "version") if not report.get(k))
    if missing:
        return dict(result, status="needs_info", missing=missing)
    if "version" not in result or report != {**SIGNATURE, "version": version}:
        return dict(result, status="needs_review", reason="unsupported report")
    normal = (EXPERIMENTS / "attempts.csv").read_text(encoding="utf-8")
    inputs = {
        "report": report,
        "normal": normal,
        "conflict": normal + "E,3,failed\n",
        "python": sys.version.split()[0],
        "scripts": {k: digest(v.read_bytes()) for k, v in BUILDS.items()},
        "driver": digest(Path(__file__).read_bytes()),
    }
    key = digest(encoded(inputs))
    path = out / f"case-{key}.json"
    result.update(case=report["case"], evidence=path.name)
    if not path.exists():
        runs = {k: replay(BUILDS[k], inputs) for k in dict.fromkeys((version, "v2"))}
        status = verdict(version, runs)
        record = dict(result, status=status, inputs=inputs, runs=runs)
        if allow_proposal and status == "reproduced":
            candidate = propose(out, key, inputs)
            if candidate:
                result["proposal"] = record["proposal"] = candidate["patch"]
                record["candidate"] = candidate
        if publish(path, record):
            return dict(result, status=status)
    previous = json.loads(path.read_bytes())
    if previous["inputs"] != inputs or previous["status"] != verdict(version, previous["runs"]):
        raise ValueError("stored evidence does not match the requested case")
    return dict(result, status="duplicate", original_status=previous["status"],
                original_source=previous["source"])


def main():
    if len(sys.argv) > 1 and sys.argv[1] in {"investigate", "continue", "replay"}:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from benny_case import main as investigate
        return investigate(sys.argv[1:])
    parser = argparse.ArgumentParser(
        description=__doc__, epilog="For new reports: benny.py investigate --help")
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--propose", action="store_true", help="test a local restoration draft")
    args = parser.parse_args()
    try:
        args.out.mkdir(parents=True, exist_ok=True)
        result = triage(args.input.read_bytes(), args.out, args.propose)
        publish(args.out / f"receipt-{digest(encoded(result))}.json", result)
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired, RecursionError) as exc:
        print(json.dumps({"status": "error", "message": str(exc)}), file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
