"""Replay both Arena patches under the same trusted map and held-out examples."""
import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import arena_engineer as engine
from arena import ROLES, digest, read, write


def compare(args):
    project, brief, repo = engine.load_inputs(args)
    plan = read(args.run / "plan.json")
    receipt = json.loads(read(args.run / "b/receipt.json"))
    answers = {seat: read(args.run / seat / "answer.txt") for seat in ("a", "b")}
    commit = engine.git(repo, "rev-parse", "HEAD").strip()
    if (receipt.get("mode") != "engineering" or receipt["model"] != ROLES["B"]
            or receipt["commit"] != commit or digest(plan) != receipt["plan_sha256"]
            or json.loads(plan)["roles"] != ROLES or digest(brief["task"]) != receipt["input_sha256"]
            or digest(answers["b"]) != receipt["answer_sha256"]
            or any(read(args.run / seat / "task.txt") != brief["task"] for seat in answers)):
        raise ValueError("Mismatched engineering candidate")
    files = engine.snapshot(repo, commit, project)
    tests = load_cases(project, brief, args.extra)
    out = args.out.resolve()
    if out.is_relative_to(repo):
        raise ValueError("Use an external directory")
    return evaluate(project, files, tests, answers, out, commit, digest(plan))


def load_cases(project, brief, extra_paths):
    if len(extra_paths) > 8:
        raise ValueError("Use at most 8 holdouts")
    tests = [brief]
    for path in extra_paths:
        extra = engine.load_brief(path, web=project.get("driver") == "web")
        if extra["task"] != brief["task"] or any(t["stdin"] == extra["stdin"] for t in tests):
            raise ValueError("Expected the same task and unique holdout examples")
        tests.append(extra)
    return tests


def evidence(root):
    """Bind raw observations, including browser media, independently of their verdict."""
    manifest = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError("Linked check evidence")
        if path == root / "match.json" or path.is_dir():
            continue
        if not path.is_file():
            raise ValueError("Expected regular evidence files")
        with path.open("rb") as f:
            manifest[path.relative_to(root).as_posix()] = file_digest(f, "sha256").hexdigest()
    return manifest


def patch_changes(files, patch, editable):
    if len(patch.encode()) > 16000:
        raise ValueError("Oversized patch")
    updated = engine.replay_patch(files, patch)
    changed = {name: updated[name] for name in files if files[name] != updated[name]}
    if not changed or not changed.keys() <= editable:
        raise ValueError("Patch outside editable scope")
    return changed


def evaluate(project, files, tests, answers, out, commit, plan_sha, *, malformed=None):
    """Replay labeled patches from a single trusted snapshot, including all holdouts."""
    if not answers or not all(re.fullmatch(r"[a-z][a-z0-9-]{0,31}", key) for key in answers):
        raise ValueError("Expected simple patch labels")
    out.mkdir(mode=0o700)
    patches = {seat: digest(patch) for seat, patch in answers.items()}
    summary = dict(commit=commit, plan_sha256=plan_sha, patches=patches,
                   **engine.fingerprints(project, tests[0], files), checks={})
    editable = set(project["editable"])
    changes = {}
    for index, task in enumerate(tests):
        folder = out / str(index)
        folder.mkdir()
        write(folder / "brief.json", task)
        before = engine.measure(files.copy(), project, task, folder / "original.media")
        write(folder / "before.json", before)
        expectation = engine.expected_observation(task)
        failure = engine.baseline_failure(before, expectation)
        if (failure and (index == 0 or failure != "not_reproduced")
                or before["suite"]["exit"] or before["control"]["exit"]):
            raise ValueError("Unverified baseline")
        for seat, patch in answers.items():
            try:
                # Reuse only checked source strings. Each measurement gets its own tree.
                if patch not in changes:
                    changes[patch] = patch_changes(files, patch, editable)
                after = engine.measure(files | changes[patch], project, task, folder / (seat + ".media"))
                write(folder / (seat + ".json"), after)
                checks = engine.verification_checks(before, after, expectation)
            except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError):
                checks = {"patch_or_execution": False}
            summary["checks"].setdefault(seat, []).append(checks)
    summary["eligible"] = [s for s, runs in summary["checks"].items() if all(all(r.values()) for r in runs)]
    summary["evidence"] = evidence(out)
    if malformed:
        summary["malformed"] = malformed
    write(out / "match.json", summary)
    return summary


if __name__ == "__main__":
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for arg in ("map", "brief", "run", "out"):
        p.add_argument("--" + arg, type=Path, required=True)
    p.add_argument("--extra", type=Path, action="append", default=[])
    try:
        result = compare(p.parse_args())
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        print(json.dumps(dict(status="blocked", reason=type(exc).__name__)), file=sys.stderr)
        sys.exit(1)
    print(json.dumps({k: result[k] for k in ("commit", "eligible", "checks")}))
    sys.exit(0 if result["eligible"] else 1)
