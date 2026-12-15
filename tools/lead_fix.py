"""Reproduce a GitHub check annotation and, if authorized, follow one corrective push."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
import benny_case as case
from benny_draft import github, preview
from benny_intake import coordinates
from benny_project import git
from lead_ci import inspect_pr, SHA
import lead_feedback
from lead_pr import _bind, _read_report, _save, parse, private_output, run


def pull(target):
    repo, number = target["repository"], target["pr"]
    data = github("GET", f"repos/{repo}/pulls/{number}")
    if (data["number"] != number or
            any(data[k]["repo"]["full_name"].lower() != repo.lower() for k in ("head", "base"))
            or data["head"]["ref"] != target["branch"] or data["base"]["ref"] == target["branch"]):
        raise ValueError("PR identity mismatch or fork")
    return data


def review_target(pr):
    base = pr["base"]
    return {"ref": base["ref"], "sha": base.get("sha"), "draft": pr["draft"]}


def annotation(target, editable):
    base = "repos/" + target["repository"]
    head = target["head"]
    checks = github("GET", f"{base}/commits/{head}/check-runs?per_page=100")
    if checks["total_count"] != len(checks["check_runs"]):
        raise ValueError("Incomplete check set")
    selected = [check for check in checks["check_runs"]
                if check["head_sha"] == head and check["name"] == target["check"]
                and check["app"]["slug"] == "github-actions"]
    if (len(selected) != 1 or type(selected[0]["id"]) is not int or selected[0]["id"] <= 0
            or selected[0]["conclusion"] != "failure"):
        raise ValueError("No unique failing Actions check")
    if (target.get("ci_diagnostics") or "status" in selected[0]) and selected[0].get("status") != "completed":
        raise ValueError("Incomplete GitHub Actions check")
    number = selected[0]["id"]
    annotations = github("GET", f"{base}/check-runs/{number}/annotations?per_page=100")
    if len(annotations) != selected[0]["output"]["annotations_count"]:
        raise ValueError("Incomplete check annotations")
    reports = [entry for entry in annotations if entry.get("title") == "Poteto regression"
               and entry.get("annotation_level") == "failure" and entry.get("path") in editable]
    if not reports and target.get("ci_diagnostics"):
        return lead_feedback.ci_packet(target, selected[0], annotations, github)
    message = reports[0].get("message") if len(reports) == 1 else None
    if (not isinstance(message, str) or not 1 <= len(message.strip()) <= 4000 or "\x00" in message):
        raise ValueError("Need a single bounded application regression annotation")
    if lead_feedback.SECRET.search(message):
        raise ValueError("Invalid or sensitive CI annotation")
    return {"check": number, "report": message, "path": reports[0]["path"]}


def build_commit(repo, head, patch):
    # No changes to the operator's working tree, branch or index.
    with TemporaryDirectory() as temp:
        def invoke(*args, data=None):
            result = subprocess.run(["git", "-C", repo, *args], input=data, check=True,
                                    env={**os.environ, "GIT_INDEX_FILE": str(Path(temp) / "index")},
                                    timeout=30, capture_output=True)
            return result.stdout.decode().strip()
        invoke("read-tree", head)
        invoke("apply", "--cached", "--whitespace=error", "-", data=patch)
        tree = invoke("write-tree")
        return invoke("commit-tree", tree, "-p", head,
                      "-m", "fix(app): address the independently verified CI regression")


def push_once(args, target, folder, *, campaign_gate=None):
    if args.push is not True or args.codex is not True:
        raise ValueError("Explicit repair and push authority required")
    repo, branch, head = args.repo, target["branch"], target["head"]
    name = target["repository"]
    packet, vote = case.read(folder / "case.json"), case.read(folder / "result.json")
    if (case.fingerprint(packet) != folder.name or packet["repo"] != str(repo)
            or packet["commit"] != head or packet["project"] != case.read(args.map)
            or packet["report"].get("target_pr") != f"https://github.com/{name}/pull/{target['pr']}"
            or vote["status"] != "ready_for_review" or packet["verify"]
            or case.read(folder / "replayed.json") != {"proof": vote["proof"]}):
        raise ValueError("Reviewed case no longer matches")
    patch, changes = preview(folder, packet, vote)
    if any(p.startswith((".github/", ".git/")) for p in changes):
        raise ValueError("Workflow and Git metadata changes are prohibited")
    dest = f"https://github.com/{name}.git"
    if git(repo, "remote", "get-url", "--push", "origin").strip().removesuffix(".git") != dest[:-4]:
        raise ValueError("Mismatched HTTPS repository")
    meta = github("GET", f"repos/{name}")
    if meta["full_name"] != name or branch in {meta["default_branch"], "main", "master"}:
        raise ValueError("Refusing default or shared branch")
    new = build_commit(repo, head, patch)
    if target["check"]:
        current = annotation(target, packet["project"]["editable"])
        if current != case.read(args.out / "annotation.json") or current["report"] != packet["report"]["text"]:
            raise ValueError("Failing check changed during repair")
    elif not (_read_report(args.report) == _read_report(args.out / "failure.txt") == packet["report"]["text"]):
        raise ValueError("Local report changed during repair")
    state = inspect_pr(name, target["pr"], head, inspect_draft=args.inspect_draft)
    pr = pull(target)
    eligible = state["state"] == "failed" if campaign_gate is None else campaign_gate(state, pr)
    if (not eligible or state["head"] != head or state.get("action_required") or state.get("pending_checks")
            or pr["state"] != "open" or pr["head"]["sha"] != head
            or review_target(pr) != case.read(args.out / "review-target.json")
            or pr["draft"] and not args.inspect_draft):
        raise ValueError("Live PR changed")
    if (args.out / "intent.json").exists() or (args.out / "intent.json").is_symlink():
        raise ValueError("Push already reserved")
    _bind(args.out / "intent.json", {"commit": new, "parent": head, "patch": vote["patch_sha256"]})
    # Non-forcing, exact single ref. An ambiguous result is reconciled by reading the PR.
    subprocess.run(["git", "-C", repo, "push", "--no-follow-tags", dest,
                    f"{new}:refs/heads/{branch}"], stdin=subprocess.DEVNULL, capture_output=True,
                   timeout=90, check=True)
    return new


def follow(args, target):
    out = args.out
    _bind(out / "binding.json", target)
    pr = pull(target)
    intent = out / "intent.json"
    observed = pr["head"]["sha"]
    original = target["head"]
    if intent.exists():
        prior = case.read(intent)
        if prior["parent"] != original or observed != prior["commit"]:
            return {"status": "needs_reconciliation", "head": observed}
        original = prior["commit"]
    if observed != original:
        return {"status": "head_changed", "head": observed}
    if pr["state"] != "open" or pr["draft"] and not args.inspect_draft:
        return {"status": "blocked", "head": observed, "reason": "closed_or_draft"}
    state = inspect_pr(target["repository"], target["pr"], observed, inspect_draft=args.inspect_draft)
    _save(out / "latest.json", state)
    if intent.exists() or state["state"] != "failed" or not args.codex:
        return {"status": state["state"], "remote": state, "head": observed,
                "pushed": intent.exists()}
    if state.get("action_required") or state.get("pending_checks"):
        return {"status": "pending", "remote": state, "head": observed, "pushed": False}
    _bind(out / "review-target.json", review_target(pr))
    if git(args.repo, "rev-parse", "HEAD").strip() != original:
        raise ValueError("Checkout is not at the failing head")
    report = out / "failure.txt"
    if args.report:
        body = _read_report(args.report)
    else:
        found = annotation(target, case.read(args.map)["editable"])
        _bind(out / "annotation.json", found)
        body = found["report"]
    if not report.exists():
        with report.open("x", encoding="utf-8", newline="") as f:
            f.write(body)
    if _read_report(report) != body:
        raise ValueError("Report changed")
    flags = ["--repository", target["repository"], "--pr", str(target["pr"]), "--head", original,
             "--out", str(out / "monitor"), "--failure-report", str(report), "--map", str(args.map),
             "--repo", str(args.repo), "--codex", "--reworks", str(args.reworks),
             "--replacements", str(args.replacements)]
    result = run(parse(flags + (["--inspect-draft"] if args.inspect_draft else [])))
    local = result["local"]
    if not local:
        return {"status": result["observation"]["state"], "remote": result["observation"]}
    status = local.get("previous_status", local["status"])
    if status != "ready_for_review" or local["proposal_recheck"] != "passed" or not args.push:
        return {"status": status, "remote": result["observation"], "local": local}
    new = push_once(args, target, out / "monitor" / local["case"])
    return {"status": "pending", "head": new, "pushed": True, "local": local}


def execute(args):
    coordinates(args.repository, args.pr)
    if (not SHA.fullmatch(args.head) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,150}", args.branch)
            or args.push and not args.codex
            or args.codex and (not args.map or not args.repo or bool(args.check) == bool(args.report))):
        raise ValueError("Invalid PR configuration or missing repair authority")
    if args.repo:
        args.repo = args.repo.resolve(strict=True)
    if args.out.is_symlink():
        raise ValueError("Invalid PR output directory")
    target = dict(repository=args.repository, pr=args.pr, branch=args.branch, head=args.head,
                  check=args.check, draft=args.inspect_draft)
    private_output(args.out)
    fd = os.open(args.out / "follow.lock", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return follow(args, target)


def options(argv=None):
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--repository", required=True)
    p.add_argument("--pr", type=int, required=True)
    p.add_argument("--branch", required=True)
    p.add_argument("--head", required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--inspect-draft", action="store_true")
    p.add_argument("--codex", action="store_true")
    p.add_argument("--push", action="store_true")
    p.add_argument("--repo", type=Path)
    p.add_argument("--map", type=Path)
    p.add_argument("--check")
    p.add_argument("--report", type=Path)
    for name in ("reworks", "replacements"):
        p.add_argument("--" + name, type=int, choices=range(3), default=0)
    return p.parse_args(argv)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        print(json.dumps(execute(options())))
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError) as e:
        print(json.dumps({"status": "blocked", "reason": type(e).__name__}), file=sys.stderr)
        sys.exit(1)
