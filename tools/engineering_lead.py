"""Run a bounded, resumable queue of trusted engineering assignments."""
import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from uuid import uuid4

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
import benny_case as case
import benny_watch
import engineering_memory as memory
import lead_fix
import sandcastle
from lead_ci import SHA, InspectionError
from lead_pr import _bind, _save, _log

# The plan supplies data. External authority comes from invocation flags.
KINDS = {
    "acceptance": ({"repo", "map", "base"}, {"fixture", "fork_report"}),
    "qa": ({"repo", "map"}, set()),
    "feature": ({"repo", "map", "input"}, set()),
    "feedback": ({"repo", "map", "input"}, set()),
    "candidate": ({"repo", "map", "version", "review"}, set()),
    "pr": ({"repository", "pr", "branch"}, {"inspect_draft", "check", "repo", "map", "input"}),
}
NAME = re.compile(r"[a-z][a-z0-9_-]{0,47}")
SUCCESS = {"passed"}
POLL = {"pending", "review_required", "unavailable"}
PROPOSALS = {"ready_for_review", "draft_green"}
ERRORS = (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def assignments(file):
    raw = case.read(file)
    require(isinstance(raw, dict) and set(raw) == {"tasks"} and isinstance(raw["tasks"], list)
            and 1 <= len(raw["tasks"]) <= 100, "Expected 1–100 tasks")
    tasks = {}
    prs = set()
    for item in raw["tasks"]:
        require(isinstance(item, dict) and item.get("kind") in KINDS, "Unknown assignment")
        t = item.copy()
        required, optional = KINDS[t["kind"]]
        require(required | {"id", "head"} <= set(t)
                and not set(t) - required - optional - {"kind", "id", "head", "depends_on"},
                "Unexpected or missing task fields")
        name = t["id"]
        require(NAME.fullmatch(name) and name not in tasks and SHA.fullmatch(t["head"])
                and t["head"] == t["head"].lower(), "Expected unique name and full lowercase commit")
        deps = t.setdefault("depends_on", [])
        require(isinstance(deps, list) and all(isinstance(x, str) for x in deps)
                and len(set(deps)) == len(deps), "Invalid dependencies")
        for key in ("repo", "map", "input", "review"):
            if key in t:
                path = (file.parent / t[key]).resolve(strict=True)
                require(path.is_dir() if key == "repo" else path.is_file(), "Invalid project path")
                t[key] = str(path)
                if key in {"map", "input"}:
                    require(path.stat().st_size <= 65536, "Oversized input")
                    t[key + "_sha256"] = sha256(path.read_bytes()).hexdigest()
        if t["kind"] == "acceptance":
            require(isinstance(t["base"], str) and (SHA.fullmatch(t["base"]) or
                    t["base"].startswith(("refs/heads/", "refs/remotes/"))), "Expected upstream ref or SHA")
            for key in ("fixture", "fork_report"):
                if key in t:
                    target = (file.parent / t[key]).resolve(strict=True)
                    require(target.is_dir() if key == "fixture" else target.is_file(), "Invalid evidence input")
                    t[key] = str(target)
        if t["kind"] == "pr":
            lead_fix.coordinates(t["repository"], t["pr"])
            require(t["pr"] <= 2147483647 and re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_./-]{0,150}", t["branch"])
                    and ("check" not in t or (isinstance(t["check"], str)
                        and 0 < len(t["check"]) <= 200 and not t["check"].startswith("-"))),
                    "Malformed PR task")
            identity = t["repository"].lower(), t["pr"]
            require(identity not in prs and type(t.get("inspect_draft", False)) is bool,
                    "Duplicate PR or invalid draft flag")
            prs.add(identity)
            repair = set(t) & {"input", "map", "check", "repo"}
            require(not repair or repair in ({"input", "map", "repo"}, {"check", "map", "repo"}),
                    "PR repair requires checkout, map and one report source")
        if t["kind"] == "candidate":
            require(sandcastle.VERSION.fullmatch(t["version"]), "Unexpected release version")
        tasks[name] = t
    done = set()
    while len(done) != len(tasks):
        eligible = {n for n, t in tasks.items() if set(t["depends_on"]) <= done} - done
        require(eligible, "Missing or cyclic dependencies")
        done.update(eligible)
    return tasks


def prepare(t, root):
    """Freeze the exact inputs, even if the source files change during a shift."""
    root.mkdir(exist_ok=True, mode=0o700)
    result = t.copy()
    for key in ("map", "input"):
        if key in t:
            destination = root / (key + ".frozen")
            if not destination.exists():
                with destination.open("xb") as f:
                    f.write(Path(t[key]).read_bytes())
            require(not destination.is_symlink()
                    and sha256(destination.read_bytes()).hexdigest() == t[key + "_sha256"],
                    "Changed input")
            result[key] = str(destination)
    return result


def follow(t, root, args):
    flags = ["--out", str(root / "follow"), "--repository", t["repository"], "--pr", str(t["pr"]),
             "--head", t["head"], "--branch", t["branch"]]
    if t.get("inspect_draft"):
        flags.append("--inspect-draft")
    for key in ("repo", "map", "input", "check"):
        if key in t:
            flags.extend(["--report" if key == "input" else "--" + key, t[key]])
    if "map" in t and args.codex:
        flags += ["--codex", "--reworks", str(args.reworks), "--replacements", str(args.replacements)]
    if t["id"] in args.push_task:
        flags.append("--push")
    return lead_fix.execute(lead_fix.options(flags))


def investigate(t, root, args):
    task = case.parse(["investigate", "--repo", t["repo"], "--map", t["map"], "--input", t["input"],
                       "--source", "local://lead/" + t["id"], "--out", str(root / "cases")])
    folder = case.create(task)
    require(case.read(folder / "case.json")["commit"] == t["head"], "Case baseline changed")
    result = benny_watch.handle(args, folder)
    verdict = result.get("previous", result)
    require(verdict["status"] not in SUCCESS | {"draft_green"}, "Invalid case status")
    return {**verdict, "case": result["case"]}


def check_qa(folder, task, expected=None):
    require(folder.is_dir() and not folder.is_symlink(), "Missing QA directory")
    path = folder / "report.json"
    if expected:
        require(sandcastle.digest(path) == expected, "Changed QA report")
    record = case.read(path)
    require(record["commit"] == task["head"] and record["status"] == "passed"
            and record["map_sha256"] == task["map_sha256"] == sandcastle.digest(folder / "map.json")
            and record["checks"] and all(x["status"] == "passed" for x in record["checks"])
            and isinstance(record["artifacts"], dict), "Invalid QA result")
    for name, digest in record["artifacts"].items():
        require(Path(name).name == name and sandcastle.digest(folder / name) == digest,
                "Changed QA artifact")
    return record


def project(t, root, args):
    kind = t["kind"]
    entry = {"qa": "project_qa.py", "candidate": "sandcastle.py", "feature": "lead_feature.py"}[kind]
    output = root / ("work" if kind == "feature" else "run-" + uuid4().hex)
    flags = []
    if kind == "candidate":
        flags += ["prepare", "--version", t["version"], "--review", t["review"]]
    if kind == "feature":
        flags += ["--input", t["input"]]
        if args.codex:
            flags.append("--codex")
    prefix = [sys.executable, "-IB", str(TOOLS / entry)]
    command = [*prefix, *flags, "--repo", t["repo"],
               "--map", t["map"], "--commit", t["head"], "--out", str(output)]
    record = None
    if kind == "feature" and output.exists():
        job = case.read(output / "task.json")
        expected = dict(repo=t["repo"], commit=t["head"], spec=case.read(Path(t["input"])),
                        project=case.read(Path(t["map"])))
        require(job == expected, "Feature request changed")
        if (output / "report.json").exists():
            record = case.read(output / "report.json")
        command = [*prefix, "--continue", str(output)] + (["--codex"] if args.codex else [])
    if record is None:
        p = subprocess.run(command, capture_output=True, timeout=1500, stdin=subprocess.DEVNULL)
        if not p.stdout:
            raise RuntimeError("Worker did not produce a result")
        record = json.loads(p.stdout)
        if record["status"] in SUCCESS | PROPOSALS:
            require(p.returncode == 0, "Worker exit mismatch")
    if kind != "qa":
        require(record["status"] not in SUCCESS | {"draft_green"}, "Invalid proposal status")
    if kind == "feature" and record["status"] == "ready_for_review":
        proof = subprocess.run([*prefix, "--replay", str(output)], capture_output=True,
                               timeout=300, check=True, stdin=subprocess.DEVNULL)
        checked = json.loads(proof.stdout)
        require(checked["status"] == "replay_passed" and checked["commit"] == t["head"]
                and checked["proof"] == record["proof"], "Feature replay mismatch")
    if kind == "qa" and record["status"] == "passed":
        require(check_qa(output, t) == record, "Worker result mismatch")
    return dict(status=record["status"], evidence=output.name,
                **{k: record[k] for k in ("digest", "patch_sha256") if k in record})


def acceptance_task(t, root, memory, *, reuse):
    import acceptance
    repo, target = Path(t["repo"]), root / "acceptance"
    if acceptance.revision(repo, "HEAD") != t["head"]:
        return dict(status="stale", reason="changed_candidate")
    result = acceptance.verify(repo, t["base"], "HEAD", Path(t["map"]), target,
                               memory=memory, reuse=reuse,
                               expected={"head": t["head"], "config": t["map_sha256"]},
                               fixture=Path(t["fixture"]) if "fixture" in t else None,
                               fork=Path(t["fork_report"]) if "fork_report" in t else None)
    if result.get("head", t["head"]) != t["head"]:
        return dict(status="stale", reason="changed_candidate")
    return {k: v for k, v in result.items() if k != "inputs"}


def execute(task, root, args):
    try:
        t = prepare(task, root)
        if t["kind"] == "pr":
            return follow(t, root, args)
        if t["kind"] == "acceptance":
            return acceptance_task(t, root, getattr(args, "memory", None), reuse=False)
        require(case.git(t["repo"], "rev-parse", "HEAD").strip() == t["head"], "Stale project")
        if t["kind"] == "feedback":
            return investigate(t, root, args)
        result = project(t, root, args)
        lessons = root / "lessons.json"
        if (t["kind"] == "qa" and result["status"] == "passed" and lessons.exists()
                and case.read(lessons)["repeat_qa"]):
            # Re-run from a fresh archive after failure on this exact map.
            report = root / result["evidence"] / "report.json"
            first_sha = sha256(report.read_bytes()).hexdigest()
            repeat = project(t, root, args)
            check_qa(report.parent, t, first_sha)
            return dict(repeat, repeated_after_failure=True, first_evidence=result["evidence"],
                        first_report_sha256=first_sha)
        return result
    except InspectionError:
        return dict(status="unavailable", reason="github_query_failed")
    except ERRORS as error:
        return dict(status="blocked", reason=type(error).__name__)


def shift(tasks, args, state):
    """Each dependency is evaluated in this sweep, never from a previous green PR."""
    out = args.out
    pending = set(tasks)
    current = {}
    history = getattr(args, "memory", None) or out / ".history.sqlite"

    def reserve(name):
        prior = state.get(name, {})
        status = prior.get("status", "")
        task = tasks[name]
        if task["kind"] == "acceptance" and status:
            return acceptance_task(prepare(task, out / name), out / name, getattr(args, "memory", None),
                                   reuse=True)
        if status in SUCCESS and task["kind"] not in ("qa", "pr"):
            return {"status": "blocked", "reason": "invalid_cached_result"}
        if task["kind"] == "feature":
            report = out / name / "work" / "report.json"
            if report.is_file() and status in {"running", "blocked", "needs_reconciliation"}:
                return None
            if status == "running":
                return {"status": "needs_reconciliation"}
            if status == "ready_for_review":
                if not report.is_file():
                    return {"status": "blocked", "reason": "missing_feature_evidence"}
                return None
            if status and not status.startswith("awaiting_"):
                return prior
        if task["kind"] == "qa" and status == "passed":
            if case.git(task["repo"], "rev-parse", "HEAD").strip() != task["head"]:
                return {"status": "blocked", "reason": "stale_qa"}
            check_qa(out / name / prior["evidence"], task, prior["report_sha256"])
            if prior.get("repeated_after_failure"):
                check_qa(out / name / prior["first_evidence"], task, prior["first_report_sha256"])
            return prior
        if task["kind"] == "qa" and status in {"failed", "blocked"}:
            return prior
        if task["kind"] == "candidate" and "digest" in prior:
            try:
                folder = out / name / prior["evidence"]
                record = sandcastle.approved(argparse.Namespace(out=folder, confirm=prior["digest"]))
                target = record["target"]
                require(target["commit"] == task["head"] and target["version"] == task["version"]
                        and target["repo"] == task["repo"] and target["review"] == task["review"]
                        and record["map_sha256"] == task["map_sha256"], "Wrong release candidate")
                sandcastle.guard(target)
                return {**prior, "status": "ready_for_review"}
            except sandcastle.Pause:
                return {**prior, "status": "paused"}
        if task["kind"] == "candidate" and status not in {"", "paused", "running"}:
            return prior
        if task["kind"] == "feedback" and status == "ready_for_review":
            folder = Path(prior["case"])
            require(folder.resolve().is_relative_to(out / name / "cases")
                    and case.git(task["repo"], "rev-parse", "HEAD").strip() == task["head"]
                    and case.read(folder / "result.json")["proof"] == prior["proof"]
                    and case.read(folder / "replayed.json") == {"proof": prior["proof"]}
                    and sha256((folder / "candidate.patch").read_bytes()).hexdigest() == prior["patch_sha256"],
                    "Missing or stale feedback evidence")
            return prior
        if task["kind"] == "feedback" and status and not status.startswith("awaiting_") and status != "running":
            return prior
        return None

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        wave = {}
        occupied = set()
        while pending or wave:
            for name in sorted(pending):
                t = tasks[name]
                if not set(t["depends_on"]) <= current.keys():
                    continue
                waiting = [p for p in t["depends_on"] if current[p]["status"] not in SUCCESS]
                if waiting:
                    current[name] = {"status": "deferred", "waiting_on": waiting}
                    pending.remove(name)
                    continue
                try:
                    cached = reserve(name)
                except ERRORS:
                    cached = {"status": "blocked", "reason": "unreadable_receipt"}
                if cached:
                    current[name] = cached
                    if t["kind"] == "acceptance" and state.get(name) != cached:
                        state[name] = cached
                        _save(out / "state.json", state)
                    pending.remove(name)
                    continue
                resources = {t[k].casefold() for k in ("repo", "repository") if k in t}
                if resources & occupied or len(wave) == args.workers:
                    continue
                permit = getattr(args, "permit", None)
                if permit is not None and not permit(t):
                    prior = state.get(name, {})
                    current[name] = (prior if prior.get("status", "").startswith("awaiting_") else
                                     {"status": "deferred", "waiting_on": ["service_limit"]})
                    pending.remove(name)
                    continue
                lessons = memory.recall(history, t)
                (out / name).mkdir(mode=0o700, exist_ok=True)
                _save(out / name / "lessons.json", lessons)
                occupied.update(resources)
                state[name] = {"status": "running"}
                _save(out / "state.json", state)
                _log(out / "events.jsonl", "started", task=name, head=t["head"])
                wave[pool.submit(execute, t, out / name, args)] = (name, resources)
                pending.remove(name)
            if not wave:
                continue
            finished, _ = wait(wave, return_when=FIRST_COMPLETED)
            for job in finished:
                name, resources = wave.pop(job)
                occupied.difference_update(resources)
                record = job.result()
                if tasks[name]["kind"] == "qa" and record["status"] == "passed":
                    report = out / name / record["evidence"] / "report.json"
                    record["report_sha256"] = sha256(report.read_bytes()).hexdigest()
                current[name] = state[name] = record
                _save(out / "state.json", state)
                _log(out / "events.jsonl", "finished", task=name, result=record["status"])
                memory.learn(history, tasks[name], record)
    board = {name: current[name]["status"] for name in tasks}
    _save(out / "summary.json", current)
    return board


def run(args):
    tasks = assignments(args.plan.resolve(strict=True))
    if getattr(args, "memory", None):
        require(not args.memory.is_symlink() and all(not args.memory.resolve().is_relative_to(t["repo"])
                for t in tasks.values() if "repo" in t), "Keep shared history outside checkouts")
    for name in args.push_task:
        require(args.codex and name in tasks and tasks[name]["kind"] == "pr"
                and "repo" in tasks[name], "Invalid push target")
    require(not args.out.is_symlink(), "Expected a private state directory")
    args.out.mkdir(parents=True, mode=0o700, exist_ok=True)
    args.out = args.out.resolve()
    fd = os.open(args.out / "queue.lock", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        binding = args.out / "plan.json"
        saved = args.out / "state.json"
        require(binding.exists() or not saved.exists(), "Queue lost its plan binding")
        state = case.read(saved) if saved.exists() else {}
        if binding.exists():
            original = case.read(binding)
            require(all(original.get(n) == tasks.get(n) and n in original for n in args.push_task),
                    "Cannot grant push authority to an unbound assignment")
        for tick in range(args.cycles):
            if tick:
                remaining = args.interval
                while remaining > 0 and not (args.out / "STOP").exists():
                    delay = min(30, remaining)
                    time.sleep(delay)
                    remaining -= delay
            if (args.out / "STOP").exists():
                return {"status": "paused"}
            if args.follow_plan and binding.exists():
                fresh = assignments(args.plan.resolve(strict=True))
                require(all(fresh.get(n) == t for n, t in case.read(binding).items()),
                        "Assignments can be appended but not changed or removed")
                tasks = fresh
                _save(binding, tasks)
            else:
                _bind(binding, tasks)
            board = shift(tasks, args, state)
            if not args.follow_plan and not set(board.values()) & POLL and not any(
                    t["kind"] == "acceptance" and board[t["id"]] in ("passed", "awaiting_online")
                    for t in tasks.values()):
                break
        values = set(board.values())
        status = ("passed" if values <= SUCCESS else
                  "ready_for_review" if values <= SUCCESS | PROPOSALS else
                  "pending" if values & POLL else "needs_attention")
        return dict(status=status, tasks=board)


def parse(argv=None):
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--plan", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--workers", type=int, choices=range(1, 5), default=2)
    p.add_argument("--cycles", type=int, default=1)
    p.add_argument("--interval", type=int, default=60)
    p.add_argument("--follow-plan", action="store_true", help="Accept additions to a trusted local plan")
    p.add_argument("--memory", type=Path, help="Share a private local history across trusted queues")
    p.add_argument("--codex", action="store_true")
    p.add_argument("--push-task", action="append", default=[], metavar="PR_TASK_ID")
    for key in ("reworks", "replacements"):
        p.add_argument("--" + key, type=int, choices=range(3), default=0)
    p.set_defaults(publish=None)
    args = p.parse_args(argv)
    require(1 <= args.cycles <= 1440 and 30 <= args.interval <= 3600, "Invalid polling limits")
    return args


if __name__ == "__main__":
    os.umask(0o077)
    try:
        result = run(parse())
    except ERRORS as exc:
        print(json.dumps({"status": "blocked", "reason": type(exc).__name__}), file=sys.stderr)
        sys.exit(1)
    print(json.dumps(result))
    sys.exit(0 if result["status"] in {"passed", "ready_for_review"} else 2)
