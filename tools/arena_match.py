"""Replay both Arena patches under the same trusted map and held-out examples."""
import argparse
import json
import os
from pathlib import Path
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
    tests = [brief]
    for path in args.extra:
        extra = engine.load_brief(path, web=project.get("driver") == "web")
        if extra["task"] != brief["task"] or any(t["stdin"] == extra["stdin"] for t in tests):
            raise ValueError("Expected the same task and unique holdout examples")
        tests.append(extra)
    out = args.out.resolve()
    if out.is_relative_to(repo) or len(tests) > 9:
        raise ValueError("Use an external directory and at most 8 holdouts")
    out.mkdir(mode=0o700)
    patches = {seat: digest(patch) for seat, patch in answers.items()}
    summary = dict(commit=commit, plan_sha256=digest(plan), patches=patches,
                   **engine.fingerprints(project, brief, files), checks={})
    for index, task in enumerate(tests):
        folder = out / str(index)
        folder.mkdir()
        write(folder / "brief.json", task)
        before = engine.measure(files, project, task, folder / "original.media")
        write(folder / "before.json", before)
        expectation = engine.expected_observation(task)
        failure = engine.baseline_failure(before, expectation)
        if (failure and (index == 0 or failure != "not_reproduced")
                or before["suite"]["exit"] or before["control"]["exit"]):
            raise ValueError("Unverified baseline")
        for seat, patch in answers.items():
            try:
                if len(patch.encode()) > 16000:
                    raise ValueError("Oversized patch")
                updated = engine.replay_patch(files, patch)
                changed = {name for name in files if files[name] != updated[name]}
                if not changed or changed - set(project["editable"]):
                    raise ValueError("Patch outside editable scope")
                after = engine.measure(updated, project, task, folder / (seat + ".media"))
                write(folder / (seat + ".json"), after)
                checks = engine.verification_checks(before, after, expectation)
            except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError):
                checks = {"patch_or_execution": False}
            summary["checks"].setdefault(seat, []).append(checks)
    summary["eligible"] = [s for s, runs in summary["checks"].items() if all(all(r.values()) for r in runs)]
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
