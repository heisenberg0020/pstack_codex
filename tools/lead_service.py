"""Supervise a trusted append-only engineering plan on an always-on POSIX host."""
import argparse
from contextlib import contextmanager
from datetime import datetime
import fcntl
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engineering_lead as lead
from lead_pr import _bind, _log, _save


@contextmanager
def locked(path):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def enqueue(plan, source):
    """Atomically validate and append, with idempotent retries of identical inputs."""
    lead.require(not plan.is_symlink() and plan.resolve() != source.resolve(), "Invalid plan path")
    plan = plan.resolve()
    incoming = lead.case.read(source)
    additions = incoming["tasks"] if isinstance(incoming, dict) and set(incoming) == {"tasks"} else [incoming]
    lead.require(isinstance(additions, list) and 1 <= len(additions) <= 100, "Expected new tasks")
    with locked(plan.with_name(plan.name + ".lock")):
        existing = lead.case.read(plan) if plan.exists() else {"tasks": []}
        lead.require(isinstance(existing, dict) and set(existing) == {"tasks"}
                     and isinstance(existing["tasks"], list), "Invalid plan")
        tasks = existing["tasks"]
        initial = len(tasks)
        for item in additions:
            if item not in tasks:
                tasks.append(item)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=plan.parent, delete=False) as f:
            tmp = Path(f.name)
            try:
                json.dump(existing, f, ensure_ascii=False, indent=2)
                f.write("\n")
                f.flush()
                os.fsync(f.fileno())
                lead.assignments(tmp)
                tmp.replace(plan)
            finally:
                tmp.unlink(missing_ok=True)
    return dict(status="enqueued", added=len(tasks) - initial, total=len(tasks))


def parse(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    subs = parser.add_subparsers(dest="command", required=True)
    append = subs.add_parser("enqueue", allow_abbrev=False)
    append.add_argument("--plan", required=True, type=Path)
    append.add_argument("--input", required=True, type=Path)
    run = subs.add_parser("run", allow_abbrev=False)
    for key in ("plan", "repo", "out"):
        run.add_argument("--" + key, required=True, type=Path)
    run.add_argument("--until", required=True, type=datetime.fromisoformat, help="Absolute ISO 8601 with timezone")
    run.add_argument("--max-tasks", type=int, required=True, help="Total dispatches including repeat attempts")
    run.add_argument("--max-polls", type=int, default=1440, help="Total polls across all restarts")
    run.add_argument("--polls", type=int, help="Yield earlier after this many polls in this process")
    run.add_argument("--interval", type=int, default=60)
    run.add_argument("--repository", help="Permit GitHub PR checks for this owner/repo")
    run.add_argument("--memory", type=Path, help="Optional private history shared by trusted queues")
    run.add_argument("--codex", action="store_true")
    run.add_argument("--workers", type=int, choices=range(1, 5), default=1)
    for key in ("reworks", "replacements"):
        run.add_argument("--" + key, type=int, choices=range(3), default=0)
    return parser.parse_args(argv)


def configure(args):
    lead.require(args.until.tzinfo is not None and 1 <= args.max_tasks <= 10000
                 and 1 <= args.max_polls <= 10000 and (args.polls is None or 1 <= args.polls <= 10000)
                 and 30 <= args.interval <= 3600 and (args.codex or not (args.reworks or args.replacements)),
                 "Expected bounded polls, tasks, model authority and a timezone-aware deadline")
    lead.require(not args.plan.is_symlink() and not args.out.is_symlink(), "Expected private paths")
    if args.repository is not None:
        lead.lead_fix.coordinates(args.repository, 1)
    args.out = args.out.resolve()
    args.repo = args.repo.resolve(strict=True)
    args.plan = args.plan.resolve(strict=True)
    if args.memory is not None:
        lead.require(not args.memory.is_symlink() and not args.memory.resolve().is_relative_to(args.repo),
                     "Keep history separate from the trusted checkout")
        args.memory = args.memory.resolve()
    lead.require(not args.out.is_relative_to(args.repo) and not args.plan.is_relative_to(args.out)
                 and Path(lead.case.git(args.repo, "rev-parse", "--show-toplevel").strip()).resolve() == args.repo,
                 "Keep service evidence outside the trusted checkout and separate from the plan")
    return dict(plan=str(args.plan), repo=str(args.repo), repository=args.repository,
                memory=None if args.memory is None else str(args.memory),
                until=args.until.timestamp(), max_tasks=args.max_tasks, max_polls=args.max_polls,
                interval=args.interval, workers=args.workers, codex=args.codex,
                reworks=args.reworks, replacements=args.replacements)


def read_tasks(args, prior):
    lead.require(not args.plan.is_symlink(), "Changed plan path")
    tasks = {} if lead.case.read(args.plan) == {"tasks": []} else lead.assignments(args.plan)
    lead.require(all(tasks.get(k) == v for k, v in prior.items()), "Tasks may only be appended")
    for task in tasks.values():
        lead.require("repo" not in task or task["repo"] == str(args.repo), "Unexpected checkout")
        if task["kind"] == "pr":
            lead.require(task["repository"] == args.repository, "Unapproved GitHub repository")
        for key in ("map", "review", "input", "fixture", "fork_report"):
            if key in task:
                path = Path(task[key])
                lead.require(path.is_relative_to(args.plan.parent) or path.is_relative_to(args.repo),
                             "Use inputs in the trusted checkout or plan directory")
    return tasks


def stopped(args, state):
    if (args.out / "STOP").exists() or (args.out / "queue/STOP").exists():
        return "paused"
    if time.time() >= args.until.timestamp():
        return "deadline_reached"
    if state["dispatches"] >= args.max_tasks:
        return "task_budget_exhausted"
    return None


def dispatch(args, tasks, state):
    queue = args.out / "queue"
    snapshot = args.out / "snapshot.json"
    items = [{k: v for k, v in t.items() if not k.endswith("_sha256")} for t in tasks.values()]
    _save(snapshot, {"tasks": items})
    job = lead.parse(["--plan", str(snapshot), "--out", str(queue), "--follow-plan",
                      "--workers", str(args.workers), "--reworks", str(args.reworks),
                      "--replacements", str(args.replacements)] + (["--codex"] if args.codex else []))
    job.memory = args.memory

    def permit(task):
        # Called synchronously by the dispatcher before every worker submission.
        name = task["id"]
        lead.require(tasks.get(name) == task, "Plan snapshot changed before dispatch")
        if stopped(args, state):
            return False
        previous = state["board"].get(name, "")
        if previous.startswith("awaiting_"):
            answer = previous.removeprefix("awaiting_") + ".json"
            if not any((queue / name).rglob(answer)):
                return False
        state["dispatches"] += 1
        state["active"].append(name)
        _save(args.out / "service.json", state)
        _log(args.out / "events.jsonl", "reserved", task=name, number=state["dispatches"])
        return True

    job.permit = permit
    result = lead.run(job)
    state["active"] = []
    if result["status"] == "paused":
        return "paused"
    state["board"] = result["tasks"]
    state["tasks"] = tasks
    return None


def supervise(args, state):
    if state["active"]:
        # A prior process exited between reserving a worker and recording the sweep.
        # Never launch another worker based on a guessed outcome.
        return "needs_reconciliation"
    for step in range(args.polls or args.max_polls):
        if state["polls"] >= args.max_polls:
            return "poll_budget_exhausted"
        if step:
            remaining = args.interval
            while remaining > 0 and not stopped(args, state):
                delay = min(5, remaining, args.until.timestamp() - time.time())
                if delay <= 0:
                    break
                time.sleep(delay)
                remaining -= delay
        if reason := stopped(args, state):
            return reason
        state["polls"] += 1
        _save(args.out / "service.json", state)
        tasks = read_tasks(args, state["tasks"])
        if tasks:
            if reason := dispatch(args, tasks, state):
                return reason
        _save(args.out / "service.json", state)
        _log(args.out / "events.jsonl", "poll", number=state["polls"], dispatches=state["dispatches"],
             tasks=state["board"])
        if reason := stopped(args, state):
            return reason
    return "poll_budget_exhausted" if state["polls"] >= args.max_polls else "yielded"


def run(args):
    config = configure(args)
    args.out.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = args.out / "service.json"
    with locked(args.out / "service.lock"):
        binding = args.out / "binding.json"
        if not binding.exists():
            lead.require(all(p.name in {"STOP", "service.lock"} for p in args.out.iterdir()),
                         "Select a new private output directory")
            _bind(binding, config)
            _save(path, dict(polls=0, dispatches=0, tasks={}, active=[], board={}))
        _bind(binding, config)
        lead.require(path.is_file() and not path.is_symlink(), "Missing service budget")
        state = lead.case.read(path)
        lead.require(type(state["dispatches"]) is int and 0 <= state["dispatches"] <= args.max_tasks
                     and type(state["polls"]) is int and 0 <= state["polls"] <= args.max_polls,
                     "Invalid usage counters")
        status = supervise(args, state)
        _save(path, state)
        result = dict(status=status, polls=state["polls"], dispatches=state["dispatches"],
                      active=state["active"], tasks=state["board"])
        _save(args.out / "latest.json", result)
        _log(args.out / "events.jsonl", "stopped", **result)
        return result


if __name__ == "__main__":
    os.umask(0o077)
    try:
        args = parse()
        result = enqueue(args.plan, args.input) if args.command == "enqueue" else run(args)
        print(json.dumps(result, ensure_ascii=False))
        if result["status"] == "needs_reconciliation":
            sys.exit(2)
    except lead.ERRORS as error:
        print(json.dumps(dict(status="blocked", reason=type(error).__name__)), file=sys.stderr)
        sys.exit(1)
