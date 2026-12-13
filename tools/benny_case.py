"""Investigate a natural-language report using Codex chat workers and local evidence."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from benny_intake import coordinates, fetch_issue, normalize
from benny_project import check_map, git, snapshot, exercise, change, make_patch, digests
from benny_reason import AwaitingAnswer, reason

ROOT = Path(__file__).resolve().parents[1]


def fingerprint(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()


def save(path, value):
    fresh = path.with_suffix(".tmp")
    with fresh.open("x", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
        f.write("\n")
    fresh.replace(path)


def read(path):
    return json.loads(path.read_bytes())


def intake(args, project):
    repo = project["repository"]
    if args.issue is not None:
        return normalize(fetch_issue(repo, args.issue), repo=repo, source="github")
    if args.event:
        return normalize(args.event.read_text(encoding="utf-8"), repo=repo, source="github")
    if args.input == Path("-"):
        text = sys.stdin.read(65537)
    else:
        text = args.text if args.text is not None else args.input.read_text(encoding="utf-8")
    if not args.source.startswith("local://"):
        raise ValueError("Conversation sources must be local:// identifiers")
    return normalize(text, repo=repo, source=args.source)


def create(args, *, target_pr=None):
    project = read(args.map)
    check_map(project)
    repo = args.repo.resolve(strict=True)
    commit = git(repo, "rev-parse", "HEAD").strip()
    if target_pr is not None:
        coordinates(project["repository"], target_pr)
        source = f"local://lead-pr/{target_pr}/{commit}"
        if (args.issue is not None or args.event is not None or args.input is not None
                or not isinstance(args.text, str) or not re.fullmatch(r"[a-f0-9]{40}", commit)
                or args.source != source):
            raise ValueError("Target PR requires an explicit local report at the checkout commit")
    report = intake(args, project)
    if target_pr is not None:
        url = f"https://github.com/{project['repository']}/pull/{target_pr}"
        # Keep explicit cross-repository refs and commit links nested under the target PR.
        links = re.findall(
            r"https://github\.com/[a-z0-9-]+/[a-z0-9_.-]+/"
            r"(?:pull/[1-9][0-9]*(?:/commits/[a-f0-9]{7,40})?|commit/[a-f0-9]{7,40})\b",
            report["text"], re.IGNORECASE | re.ASCII,
        )
        refs = [ref for ref in dict.fromkeys([*report["refs"], *links]) if ref.lower() != url.lower()]
        report.update(target_pr=url, refs=refs, gate="verify_only" if refs else "open")
    case = dict(repo=str(repo), commit=commit, report=report, project=project,
                issue=args.issue, verify=args.verify_commit)
    if getattr(args, "attachments", None):
        case["attachments"] = args.attachments
    folder = args.out.resolve() / fingerprint(case)
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not (folder / "case.json").exists():
            save(folder / "case.json", case)
    return folder


def context(case):
    repo, commit, project = case["repo"], case["commit"], case["project"]
    check_map(project)
    files = snapshot(repo, commit, project)
    history = git(repo, "log", "-5", "--format=%h %s", commit, "--", *project["editable"])
    report = case["report"]
    if "attachments" in case:
        report = dict(report, attachments=case["attachments"])
    return dict(report=report, project=project, sources=files, history=history[:1200])


def unchanged(case):
    repo, project = case["repo"], case["project"]
    if git(repo, "rev-parse", "HEAD").strip() != case["commit"]:
        raise RuntimeError("The target commit moved. Start a new case.")
    if git(repo, "status", "--porcelain", "--", *project["editable"], *project["support"]):
        raise RuntimeError("The mapped target has uncommitted changes")
    if case["issue"] is not None:
        name = project["repository"]
        latest = normalize(fetch_issue(name, case["issue"]), repo=name, source="github")
        if latest != case["report"]:
            raise RuntimeError("The report, ownership or linked changes have changed. Re-triage.")


def investigate(folder, case, replay=False):
    report = case["report"]
    if report["gate"] in {"ignored", "owned"}:
        return {"status": report["gate"]}
    if report["gate"] == "verify_only" and not case["verify"]:
        return {"status": "verify_only", "refs": report["refs"]}
    if not replay:
        unchanged(case)
    ctx = context(case)
    plan = reason(folder, "triage", ctx)
    if plan["gate"] == "owned" or (plan["gate"] == "verify_only" and not case["verify"]):
        return {"status": plan["gate"], "reason": plan["reason"]}
    performance = plan["kind"] == "performance" and "performance" in ctx["project"]
    if plan["kind"] != "bug" and not performance:
        return {"status": plan["kind"], "reason": plan["reason"], "area": plan["area"]}
    if (not plan["area"].strip() or not plan["reason"].strip()
            or plan["stdin"] == plan["control_stdin"]):
        raise ValueError("Need a distinct control and an explicit reason")
    return prove(folder, case, ctx, plan, replay)


def comparable_suite(suite):
    # unittest includes wall time in otherwise deterministic output.
    result = suite.copy()
    for k in ("stderr", "stdout"):
        result[k] = re.sub(r"(?m)^(Ran [0-9]+ tests? in )[0-9.]+s$", r"\1<elapsed>", suite[k])
    return result


def measurements(folder, label, files, project, plan, replay):
    """Retain raw evidence once. Compare observable behavior on each fresh execution."""
    path = folder / f"{label}.json"
    web = project.get("driver") == "web"
    if web:
        from benny_browser import media_manifest
        media = folder / f"{label}.media"
        result = exercise(files, project, plan, None if replay or path.exists() else media)
        result["media"] = media_manifest(media)
    else:
        result = exercise(files, project, plan)
    if path.exists():
        original = read(path)
        if (original.get("media") != result.get("media")
                or original["symptom"] != result["symptom"] or original["control"] != result["control"]
                or comparable_suite(original["suite"]) != comparable_suite(result["suite"])):
            raise RuntimeError(f"{label} results changed on fresh execution")
        return original
    if replay:
        raise RuntimeError(f"Missing {label} evidence")
    save(path, result)
    return result


def prove(folder, case, ctx, plan, replay):
    project, files = ctx["project"], ctx["sources"]
    target = {"stdout": plan["expected_stdout"], "stderr": "", "exit": 0}
    performance = plan["kind"] == "performance"
    if performance:
        from benny_performance import baseline, compare
        before, failure = baseline(folder, project, plan, files, target, replay)
        if failure:
            return {"status": failure}
    else:
        before = measurements(folder, "before", files, project, plan, replay)
        first, again = before["symptom"]
        signal = plan["wrong_signal"]
        observed = first["stdout"] + first["stderr"]
        if first == again == target:
            return {"status": "not_reproduced"}
        matched = (signal in observed) if signal else not observed
        if first != again or not matched:
            return {"status": "different_symptom"}
        if (before["control"]["exit"] or before["suite"]["exit"]
                or "Ran 0 tests in " in before["suite"]["stderr"]):
            return {"status": "baseline_failed"}
    # Only the trusted map selects the entry and independent smoke tests.
    inputs = dict(**ctx, plan=plan, before=before)
    previous = folder / "previous.json"
    if previous.exists():
        inputs["previous_attempt"] = read(previous)
    if case["verify"]:
        # Verify candidate source against original tests and data, even when the PR changes them.
        fixed = {**files, **snapshot(case["repo"], case["verify"], dict(project, support=[]))}
        patch = make_patch(files, fixed, project["editable"])
    else:
        fix = reason(folder, "repair", inputs)
        if fix["decision"] != "repair":
            return {"status": fix["decision"], "reason": fix["evidence"]}
        if not fix["cause"].strip() or not fix["evidence"].strip():
            raise ValueError("A proposed change must explain the mechanism and evidence")
        fixed = change(files, fix["edits"], project["editable"])
        prior = inputs.get("previous_attempt", {})
        rejected = prior.get("rejections", []) + ([prior] if prior.get("status") == "rejected" else [])
        if any(fixed == change(files, old["proposal"]["edits"], project["editable"]) for old in rejected):
            return {"status": "unchanged_rejection", "reason": "Unchanged rejected correction"}
        patch = make_patch(files, fixed, project["editable"])
    if performance:
        after, failure = compare(folder, project, plan, files, fixed, before, replay)
        if failure:
            return {"status": failure}
    else:
        after = measurements(folder, "after", fixed, project, plan, replay)
        if after["symptom"] != [target, target]:
            return {"status": "fix_failed"}
        if (after["control"] != before["control"] or after["suite"]["exit"]
                or comparable_suite(before["suite"]) != comparable_suite(after["suite"])):
            return {"status": "regression"}
    review = reason(folder, "review", dict(**inputs, diff=patch, after=after,
                                          verifying_commit=case["verify"]))
    if review["decision"] != "approve" or not review["evidence"].strip() or not review["risk"].strip():
        return {"status": "rejected", "reason": review["evidence"]}
    if not replay:
        unchanged(case)
    verdict = dict(status="verified_existing_fix" if case["verify"] else "ready_for_review",
                   commit=case["commit"], source=case["report"]["source"], verify=case["verify"],
                   proof=fingerprint([inputs, after, review]), patched_files=digests(fixed))
    if not case["verify"]:
        candidate = folder / "candidate.patch"
        verdict["patch_sha256"] = hashlib.sha256(patch.encode()).hexdigest()
        verdict["repair"] = fingerprint(fix)
        if candidate.is_symlink():
            raise RuntimeError("Expected a local patch file")
        if replay or candidate.exists():
            if candidate.read_bytes() != patch.encode():
                raise RuntimeError("Exported patch differs from the reviewed correction")
        else:
            with candidate.open("xb") as f:
                f.write(patch.encode())
    return verdict


def parse(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    start = actions.add_parser("investigate", help="Freeze one chat report or GitHub issue")
    inputs = start.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--text")
    inputs.add_argument("--input", type=Path, help="Plain-text report, or - for stdin")
    inputs.add_argument("--event", type=Path, help="GitHub Issue snapshot")
    inputs.add_argument("--issue", type=int, help="Live GitHub issue number, read-only")
    start.add_argument("--source", default="local://chat")
    start.add_argument("--repo", type=Path, default=ROOT)
    start.add_argument("--map", type=Path, default=ROOT / "examples/feedback/project.json")
    start.add_argument("--verify-commit", help="Existing fix, full local Git SHA. Never author a patch.")
    start.add_argument("--out", type=Path, default=ROOT / ".evidence/benny")
    actions.add_parser("continue").add_argument("folder", type=Path)
    replay = actions.add_parser("replay", help="Re-check a reviewed case without model calls")
    replay.add_argument("folder", type=Path)
    replay.add_argument("--repo", type=Path, help="Another trusted checkout containing the same commit")
    return parser.parse_args(argv)


def process(args):
    folder = create(args) if args.action == "investigate" else args.folder.resolve(strict=True)
    with (folder / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        case = read(folder / "case.json")
        if folder.name != fingerprint(case):
            raise ValueError("Changed report or mismatched case folder")
        result = folder / "result.json"
        replay = args.action == "replay"
        if result.exists() and not replay:
            unchanged(case)
            previous = read(result)
            if previous["status"] == "ready_for_review":
                patch = folder / "candidate.patch"
                if (patch.is_symlink() or hashlib.sha256(patch.read_bytes()).hexdigest()
                        != previous["patch_sha256"]):
                    raise RuntimeError("Saved proposal changed. Do not use it.")
            return dict(case=str(folder), status="duplicate", previous=previous)
        if replay and args.repo:
            case["repo"] = str(args.repo.resolve(strict=True))
        if replay and (not result.exists() or read(result)["status"] not in {
                "ready_for_review", "verified_existing_fix"}):
            raise ValueError("Replay needs a completed and reviewed case")
        try:
            verdict = investigate(folder, case, replay)
        except AwaitingAnswer as exc:
            if replay:
                raise RuntimeError("Missing original worker response") from exc
            stage = str(exc)
            return dict(case=str(folder), status="awaiting_" + stage,
                        request=str(folder / f"{stage}.request.json"),
                        response=str(folder / f"{stage}.json"))
        if replay:
            if verdict != read(result):
                raise RuntimeError("Replay did not match original evidence")
            return dict(case=str(folder), status="replay_passed", original=verdict)
        save(result, verdict)
        return dict(case=str(folder), **verdict)


def main(argv):
    os.umask(0o077)
    try:
        output = process(parse(argv))
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(json.dumps(dict(status="blocked", reason=str(exc)), ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(output, ensure_ascii=False))
    return 0
