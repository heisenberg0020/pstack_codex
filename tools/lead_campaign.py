"""Bounded, restartable CI and review repairs on a single authorized PR branch."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import benny_case as case
import lead_ci
import lead_feedback
import lead_fix as fix
from lead_pr import _bind, _log, _repair, _save, private_output

GREEN = {"passed", "draft_green"}


class Paused(RuntimeError):
    """The operator stopped a campaign before its next external action."""


def require(condition, message):
    if not condition:
        raise ValueError(message)


def options(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for key in ("repository", "branch", "head", "check"):
        parser.add_argument("--" + key, required=True)
    for key in ("repo", "map", "out"):
        parser.add_argument("--" + key, required=True, type=Path)
    parser.add_argument("--pr", required=True, type=int)
    parser.add_argument("--reviewer", action="append", default=[], help="Authorized GitHub login")
    parser.add_argument("--review-feedback", action="store_true",
                        help="Also accept ordinary PR reviews and current inline feedback")
    parser.add_argument("--ci-diagnostics", action="store_true",
                        help="Allow mapped failure annotations and bounded Actions job log diagnostics")
    parser.add_argument("--watch-reviews", action="store_true",
                        help="Use remaining polls to await an authorized review after CI passes")
    parser.add_argument("--inspect-draft", action="store_true")
    parser.add_argument("--codex", action="store_true")
    parser.add_argument("--push", action="store_true")
    parser.add_argument("--max-pushes", type=int, default=1, choices=range(1, 9))
    for name in ("reworks", "replacements"):
        parser.add_argument("--" + name, type=int, choices=range(3), default=0)
    parser.add_argument("--polls", type=int, default=1)
    parser.add_argument("--interval", type=int, default=30)
    return parser.parse_args(argv)


def config(args):
    fix.coordinates(args.repository, args.pr)
    require(args.pr <= 2147483647 and re.fullmatch("[0-9a-f]{40}", args.head)
            and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,150}", args.branch)
            and args.branch not in {"main", "master"} and 0 < len(args.check.strip()) <= 200
            and all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", name) for name in args.reviewer)
            and (1 <= len(args.reviewer) <= 10 if args.review_feedback else len(args.reviewer) <= 1)
            and (not args.watch_reviews or args.reviewer)
            and 1 <= args.polls <= 1440 and 10 <= args.interval <= 3600
            and (args.codex or not (args.push or args.reworks or args.replacements)),
            "Invalid PR, time bounds or missing Codex authority")
    require(not args.out.is_symlink(), "Use a real private evidence directory")
    args.repo = args.repo.resolve(strict=True)
    args.map = args.map.resolve(strict=True)
    args.out = args.out.resolve()
    project = case.read(args.map)
    case.check_map(project)
    origin = f"https://github.com/{args.repository}.git"
    require(not args.out.is_relative_to(args.repo) and project["repository"] == args.repository
            and Path(fix.git(args.repo, "rev-parse", "--show-toplevel").strip()).resolve() == args.repo
            and fix.git(args.repo, "rev-parse", "HEAD").strip() == args.head
            and fix.git(args.repo, "remote", "get-url", "--push", "origin").strip().removesuffix(".git")
            == origin[:-4], "Expected a same-repo HTTPS checkout at the initial PR head and external output")
    binding = dict(repository=args.repository, branch=args.branch, pr=args.pr, head=args.head,
                   check=args.check, reviewer=next(iter(args.reviewer), None), inspect_draft=args.inspect_draft,
                   repo=str(args.repo), project=project, max_pushes=args.max_pushes,
                   reworks=args.reworks, replacements=args.replacements)
    if args.review_feedback:
        binding["reviewers"] = sorted({name.lower() for name in args.reviewer})
        binding["reviewer"] = binding["reviewers"][0]
    if args.ci_diagnostics:
        binding["ci_diagnostics"] = True
    return binding


def review(target, snapshot):
    """Read the authorized feedback for this PR head. Legacy campaigns keep the marker gate."""
    path = f"repos/{target['repository']}/pulls/{target['pr']}/reviews?per_page=100"
    items = fix.github("GET", path)
    require(isinstance(items, list) and len(items) < 100, "Incomplete review history")
    if "reviewers" in target:
        count = snapshot.get("unresolved_threads", 0)
        threads = lead_ci.open_threads(target, count) if count else []
        return lead_feedback.review_packet(target, items, threads)
    decisions, reports = {}, []
    for item in items:  # GitHub lists reviews in chronological order.
        user = item["user"]["login"].lower()
        state = item["state"]
        require(state in {"COMMENTED", "PENDING", "DISMISSED", "CHANGES_REQUESTED", "APPROVED"},
                "Unknown GitHub review state")
        if state in {"CHANGES_REQUESTED", "APPROVED"}:
            decisions[user] = state
        if (state != "COMMENTED" or not target["reviewer"] or user != target["reviewer"].lower()
                or item["commit_id"] != target["head"]):
            continue
        first, _, text = (item["body"] or "").replace("\r\n", "\n").partition("\n")
        if first != "Poteto regression":
            continue
        require(type(item["id"]) is int and item["id"] > 0 and 0 < len(text.strip()) <= 4000
                and "\x00" not in text, "Malformed marked review")
        reports.append(dict(review=item["id"], author=user, report=text.strip()))
    if "CHANGES_REQUESTED" in decisions.values() or len(reports) > 1:
        return {"status": "review_required"}
    return reports[0] if reports else None


def green_check(target):
    """A different passing check cannot stand in for the configured one."""
    path = f"repos/{target['repository']}/commits/{target['head']}/check-runs?per_page=100"
    data = fix.github("GET", path)
    require(data["total_count"] == len(data["check_runs"]), "Incomplete check results")
    matches = [c for c in data["check_runs"] if c["name"] == target["check"]
               and c["head_sha"] == target["head"] and c["app"]["slug"] == "github-actions"]
    require(len(matches) <= 1, "Ambiguous GitHub Actions check")
    return (len(matches) == 1 and matches[0]["status"] == "completed"
            and matches[0]["conclusion"] == "success")


def next_round(out, binding):
    """Resume only the exact chain of locally built children. Never infer ownership from a PR ref."""
    head = binding["head"]
    source = Path(binding["repo"])
    for index in range(binding["max_pushes"] + 1):
        folder = out / f"round-{index + 1:02d}"
        intent = folder / "intent.json"
        require(not folder.is_symlink() and not intent.is_symlink(), "Invalid round path")
        if not intent.exists():
            return index, dict(binding, head=head), source, folder
        record = case.read(intent)
        source = folder / "checkout"
        require(record["parent"] == head and re.fullmatch("[0-9a-f]{40}", record["commit"])
                and not source.is_symlink() and source.is_dir()
                and fix.git(source, "rev-list", "--parents", "-n", "1", record["commit"]).strip()
                == f"{record['commit']} {head}", "Broken corrective commit chain")
        head = record["commit"]
    raise ValueError("Stored pushes exceed campaign limit")


def checkout(source, root, target):
    """Clone local objects, including a commit-tree object not referenced by any branch."""
    destination = root / "checkout"
    require(not destination.is_symlink(), "Invalid checkout path")
    expected_origin = f"https://github.com/{target['repository']}.git"
    if not destination.exists():
        subprocess.run(["git", "clone", "--quiet", "--local", "--no-hardlinks", "--no-checkout",
                        "--", source, destination], check=True, timeout=120, capture_output=True)
        fix.git(destination, "remote", "set-url", "origin", expected_origin)
        fix.git(destination, "-c", "core.hooksPath=/dev/null", "checkout", "--quiet", "--detach", target["head"])
    require(fix.git(destination, "rev-parse", "HEAD").strip() == target["head"]
            and fix.git(destination, "remote", "get-url", "--push", "origin").strip() == expected_origin
            and not fix.git(destination, "status", "--porcelain", "--", *target["project"]["editable"],
                            *target["project"]["support"]), "Round checkout changed")
    return destination


def inspect(target):
    return fix.inspect_pr(target["repository"], target["pr"], target["head"],
                          inspect_draft=target["inspect_draft"])


def tick(args, binding):
    def stop_if_requested():
        if (args.out / "STOP").exists():
            raise Paused()

    stop_if_requested()
    index, target, source, folder = next_round(args.out, binding)
    head = target["head"]
    pr = fix.pull(target)
    info = dict(head=head, pushes=index)
    if pr["head"]["sha"] != head:
        return dict(status="needs_reconciliation" if index else "head_changed",
                    observed=pr["head"]["sha"], **info)
    if pr["state"] != "open" or (pr["draft"] and not args.inspect_draft):
        return dict(status="blocked", reason="closed_or_draft", **info)
    _bind(args.out / "base.json", pr["base"]["ref"])
    state = inspect(target)
    status = state["state"]
    info["remote"] = state
    local_only = (args.review_feedback and status == "review_required" and state.get("checks_passed"))
    if status not in GREEN | {"failed"} and not local_only:
        return dict(status=status, **info)
    request = review(target, state)
    if request and request.get("status") == "review_required":
        return dict(**request, **info)
    if status in GREEN or local_only:
        if not green_check(target):
            return dict(status="pending", reason="named_check_missing_or_unsuccessful", **info)
        if not request:
            return dict(status=status, **info)
        if any(r["state"] == "CHANGES_REQUESTED" for r in request.get("reviews", [])):
            local_only = True
    if status == "failed" and state.get("pending_checks"):
        return dict(status="pending", reason="checks_still_running", **info)
    if status == "failed" and request:
        return dict(status="review_required", reason="conflicting_ci_and_review", **info)
    if status == "failed" and args.ci_diagnostics and state.get("failed_checks") != 1:
        return dict(status="review_required", reason="ambiguous_ci_failures", **info)
    info["source"] = "ci" if status == "failed" else "review"
    if index >= args.max_pushes:
        return dict(status="budget_exhausted", **info)
    if not args.codex:
        return dict(status="review_received" if request else "failed", **info)

    selected = request or fix.annotation(target, binding["project"]["editable"])
    folder.mkdir(mode=0o700, exist_ok=True)
    _bind(folder / "review-target.json", fix.review_target(pr))
    _bind(folder / "selection.json", dict(head=head, **selected))
    if not request:
        _bind(folder / "annotation.json", selected)
    report = folder / "failure.txt"
    if not report.exists():
        with report.open("x", encoding="utf-8") as f:
            f.write(selected["report"])
    require(not report.is_symlink() and report.read_text(encoding="utf-8") == selected["report"],
            "Frozen report changed")
    sub = argparse.Namespace(**vars(args))
    # A review may require a revised proposal, never another vote on the same patch.
    sub.revise_review = bool(request)
    sub.repo = checkout(source, folder, target)
    sub.out = folder
    sub.head = head
    sub.failure_report = sub.report = report
    monitor = folder / "monitor"
    require(not monitor.is_symlink(), "Invalid monitor directory")
    monitor.mkdir(mode=0o700, exist_ok=True)

    def observe(phase):
        observation = inspect(target)
        require(observation["state"] == status and not observation.get("pending_checks")
                and (status != "review_required" or observation.get("checks_passed"))
                and case.read(args.map) == binding["project"], "PR or application map changed")
        if request or args.review_feedback:
            require(review(target, observation) == request, "Review changed")
        stop_if_requested()
        _log(monitor / "observations.jsonl", phase, observation=observation)
        return observation

    local = _repair(sub, monitor, dict(target, repository=args.repository.lower()), observe,
                    expected_state=status)
    result = local.get("previous_status", local["status"])
    if local_only:
        return dict(status="review_required", reason="local_review_only", local=local, **info)
    if result != "ready_for_review" or not args.push:
        return dict(status=result, local=local, **info)

    def campaign_gate(snapshot, live):
        eligible = (snapshot["state"] == status and snapshot["head"] == head
                    and not snapshot.get("pending_checks") and live["base"]["ref"] == pr["base"]["ref"]
                    and live["draft"] == pr["draft"] and case.read(args.map) == binding["project"]
                    and (request or not args.ci_diagnostics or snapshot.get("failed_checks") == 1)
                    and review(target, snapshot) == request and (not request or green_check(target)))
        stop_if_requested()
        return eligible

    push_target = dict(target, check=None) if request else target
    require(local["proposal_recheck"] == "passed", "Independent replay failed")
    try:
        child = fix.push_once(sub, push_target, monitor / local["case"], campaign_gate=campaign_gate)
    except (OSError, subprocess.SubprocessError):
        if (folder / "intent.json").exists():
            return dict(status="needs_reconciliation", **info)
        raise
    return dict(status="pending", pushed=True, head=child, parent=head, pushes=index + 1,
                source=info["source"], local=local)


def run(args):
    binding = config(args)
    private_output(args.out)
    fd = os.open(args.out / "campaign.lock", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not (args.out / "binding.json").exists():
            require(all(p.name in {"campaign.lock", "STOP"} for p in args.out.iterdir()),
                    "Use a new or previously bound campaign directory")
        _bind(args.out / "binding.json", binding)
        for poll in range(args.polls):
            if poll:
                time.sleep(args.interval)
            try:
                result = tick(args, binding)
            except Paused:
                result = dict(status="paused")
            _save(args.out / "latest.json", result)
            _log(args.out / "events.jsonl", "observed", **result)
            watching = (args.watch_reviews and result["status"] in GREEN
                        and result["pushes"] < args.max_pushes)
            if result["status"] != "pending" and not watching:
                break
        return result


if __name__ == "__main__":
    os.umask(0o077)
    try:
        print(json.dumps(run(options()), ensure_ascii=False))
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError) as e:
        print(json.dumps({"status": "blocked", "reason": type(e).__name__,
                          "detail": str(e) if type(e) is ValueError else "Check the bound inputs and evidence"}),
              file=sys.stderr)
        sys.exit(1)
