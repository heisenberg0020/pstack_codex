"""Persist a bounded Benny inbox and recheck proven symptoms on trusted Git revisions."""
import argparse
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import benny_case as case
import benny_watch as watch
from benny_project import replay_patch
import engineering_memory as memory
from lead_pr import _bind, _log, _save

ERRORS = (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def head_of(repo):
    return case.git(repo, "rev-parse", "HEAD").strip()


def seal(folder):
    files = ("case.json", "triage.json", "before.json", "after.json", "result.json",
             "replayed.json", "candidate.patch", "repair.json", "review.json")
    return case.fingerprint([sha256((folder / name).read_bytes()).hexdigest() for name in files])


def symptom_signal(folder):
    """Only called after the independent double reproduction and baseline checks."""
    plan, before = (case.read(folder / name) for name in ("triage.json", "before.json"))
    if plan["kind"] != "bug":
        return None
    data = case.read(folder / "case.json")
    project = data["project"]
    failed = before["symptom"][0]
    expected, actual = plan["expected_stdout"].strip(), failed["stdout"].strip()
    if failed["exit"]:
        trace = failed["stderr"]
        frames = re.findall(r'(?m)^[ \t]*File "([^"\n]+)", line (\d+)', trace)
        error = re.match(r"([A-Za-z_]\w*(?:Error|Exception))(?::|$)", trace.strip().split("\n")[-1])
        site = frames[-1] if frames else None
        if project.get("driver") == "node":
            error = re.search(r"(?m)^([A-Za-z_]\w*Error|Error)(?::|$)", trace)
            node = re.search(r"(?m)^[ \t]+at (?:[^(\n]*\()?(?:file://)?([\w./-]+):(\d+):\d+\)?$", trace)
            site = node.groups() if node else None
        if not site or site[0] not in project["editable"] or not error:
            return None
        rule, detail = "same_exception_site", [site, error[1]]
    elif (not failed["stderr"] and expected != actual and
          all(re.fullmatch(r"-?[0-9]{1,40}", value) for value in (expected, actual))):
        if expected.startswith(actual) and len(expected) > len(actual):
            rule, detail = "integer_prefix", len(actual)
        elif int(actual) != int(expected):
            rule, detail = "integer_delta", int(actual) - int(expected)
        else:
            return None
    else:
        return None
    group = case.fingerprint([data["commit"], project, plan["control_stdin"],
                              before["control"], case.comparable_suite(before["suite"]), rule, detail])
    return dict(group=group, rule=rule, base=data["commit"], input=case.fingerprint(plan["stdin"]),
                proof=case.fingerprint([plan, before]))


def hypotheses(state):
    groups = {}
    for key, row in state["seen"].items():
        signal = row.get("signal")
        if signal and row["status"] not in ("stale", "owned", "ignored", "verify_only"):
            groups.setdefault(signal["group"], {})[key] = signal
    result = {}
    for digest, group in groups.items():
        if len({s["input"] for s in group.values()}) < 2:
            continue
        roots = [state["regressions"][k]["root"] for k in group if k in state["regressions"]]
        status = "candidate"
        if len(set(roots)) > 1:
            status = "different_fixes"
        elif len(roots) == len(group):
            status = "shared_fix"
        signal = next(iter(group.values()))
        result[digest] = dict(rule=signal["rule"], base=signal["base"], status=status,
                              evidence={k: s["proof"] for k, s in group.items()},
                              outcomes={k: state["seen"][k]["status"] for k in group})
    return result


def admit(args, folder, project):
    """Only exact, separately replayed corrections at the same base share a cause."""
    data = case.read(folder / "case.json")
    require(data["repo"] == str(args.repo) and data["project"] == project
            and folder.resolve().is_relative_to(args.out / "cases"), "Different case binding")
    proof = case.process(case.parse(["replay", str(folder)]))["original"]
    require(proof["status"] == "ready_for_review"
            and case.read(folder / "replayed.json") == {"proof": proof["proof"]}, "Missing replay")
    if case.read(folder / "triage.json")["kind"] != "bug":
        return None
    root = case.fingerprint([project, data["commit"], proof["patch_sha256"], proof["patched_files"]])
    return dict(folder=str(folder.relative_to(args.out)), root=root, seal=seal(folder),
                base=data["commit"], last_head=data["commit"], status="proposed", resolved=False)


def probe(args, row, head, project):
    folder = args.out / row["folder"]
    require(folder.resolve().is_relative_to(args.out / "cases") and seal(folder) == row["seal"],
            "Regression evidence changed")
    plan = case.read(folder / "triage.json")
    before = case.read(folder / "before.json")
    after = case.read(folder / "after.json")
    files = case.snapshot(args.repo, head, project)
    original = case.snapshot(args.repo, row["base"], project)
    # Preserve original test resources. Also require the new suite to pass when it changed.
    pinned = dict(files, **{k: original[k] for k in project["support"]})
    observed = case.exercise(pinned, project, plan)
    current = observed if pinned == files else case.exercise(files, project, plan)
    status = "unverified"
    if (all(r["control"] == after["control"] and r["suite"]["exit"] == 0
            and "Ran 0 tests in " not in r["suite"]["stderr"] for r in (observed, current))
            and current["symptom"] == observed["symptom"]
            and case.comparable_suite(observed["suite"]) == case.comparable_suite(after["suite"])):
        if observed["symptom"] == after["symptom"]:
            status = "resolved"
        elif observed["symptom"] == before["symptom"]:
            status = "recurrence" if row["resolved"] else "still_failing"
    require(head_of(args.repo) == head, "Checkout moved during regression check")
    return dict(status=status, head=head, root=row["root"], evidence=case.fingerprint([observed, current]))


def retry_local(args, head, project, rows, folder):
    """A prior patch can be re-proposed only on identical mapped source, never applied to the repo."""
    files = case.snapshot(args.repo, head, project)
    original = case.snapshot(args.repo, rows[0]["base"], project)
    if files != original:
        return None
    candidate = None
    for row in rows:
        source = args.out / row["folder"]
        require(seal(source) == row["seal"], "Missing or changed prior evidence")
        data = case.read(source / "case.json")
        if not data["report"]["source"].startswith("local://") or data["report"]["gate"] != "open":
            return None
        patch = (source / "candidate.patch").read_text()
        if candidate is None:
            candidate = patch
            updated = replay_patch(files, patch)
        require(candidate == patch, "Corrections differ")
        expected = case.read(source / "after.json")
        observed = case.exercise(updated, project, case.read(source / "triage.json"))
        if (observed["symptom"] != expected["symptom"] or observed["control"] != expected["control"]
                or case.comparable_suite(observed["suite"]) != case.comparable_suite(expected["suite"])):
            return None
    require(head_of(args.repo) == head, "Moved during recheck")
    target = folder.with_suffix(".patch")
    if not target.exists():
        with target.open("xb") as stream:
            stream.write(candidate.encode())
    require(not target.is_symlink() and target.read_bytes() == candidate.encode(), "Changed follow-up patch")
    return dict(status="ready_for_review", patch=str(target), patch_sha256=sha256(candidate.encode()).hexdigest())


def maintain(args, state, project, persist, guard):
    head = head_of(args.repo)
    lessons = getattr(args, "memory", None) or args.out / ".history.sqlite"
    for key, row in state["regressions"].items():
        guard()
        try:
            if row["last_head"] == head:
                folder = args.out / row["folder"]
                require(folder.resolve().is_relative_to(args.out / "cases") and seal(folder) == row["seal"],
                        "Evidence missing")
                continue
            result = probe(args, row, head, project)
        except ERRORS as exc:
            result = dict(status="unverified", head=head, root=row["root"], reason=type(exc).__name__)
        target = args.out / "checks" / head
        target.mkdir(mode=0o700, parents=True, exist_ok=True)
        _save(target / (key + ".json"), result)
        memory.learn(lessons, dict(repo=str(args.repo), kind="maintenance", head=head, id=key,
                                   map_sha256=case.fingerprint(project)), result)
        row.update(last_head=head if "reason" not in result else None, status=result["status"],
                   resolved=row["resolved"] or result["status"] == "resolved")
        _log(args.out / "events.jsonl", "recheck", symptom=key, **result)
        persist()
    # One local follow-up per correction and revision, with all independent failing symptoms.
    groups = {}
    for key, row in state["regressions"].items():
        group = groups.setdefault(row["root"], {"reports": [], "recurrences": [], "unverified": []})
        group["reports"].append(key)
        if row["status"] == "recurrence":
            group["recurrences"].append(key)
        if row["status"] == "unverified":
            group["unverified"].append(key)
    _save(args.out / "roots.json", groups)
    queue = []
    for root, group in groups.items():
        if not group["recurrences"]:
            continue
        key = group["recurrences"][0]
        folder = args.out / state["regressions"][key]["folder"]
        report = case.read(folder / "case.json")["report"]
        item = dict(head=head, root=root, symptoms=group["recurrences"], status="needs_investigation")
        if report["source"].startswith("local://"):
            follow = args.out / "followups"
            follow.mkdir(mode=0o700, exist_ok=True)
            file = follow / (root + "-" + head + ".txt")
            if not file.exists():
                with file.open("x", encoding="utf-8") as f:
                    f.write(report["text"])
            require(not file.is_symlink() and file.read_text(encoding="utf-8") == report["text"],
                    "Changed follow-up")
            item["input"] = str(file)
            rows = [state["regressions"][k] for k in group["reports"]]
            if len(group["reports"]) == len(group["recurrences"]):
                guard()
                try:
                    receipt = file.with_suffix(".json")
                    if receipt.exists():
                        retry = case.read(receipt)
                        if retry:
                            patch = file.with_suffix(".patch")
                            require(str(patch) == retry["patch"] and not patch.is_symlink()
                                    and sha256(patch.read_bytes()).hexdigest() == retry["patch_sha256"]
                                    == case.read(folder / "result.json")["patch_sha256"], "Changed retry")
                    else:
                        retry = retry_local(args, head, project, rows, file)
                        _save(receipt, retry)
                    if retry:
                        item.update(retry)
                except ERRORS as exc:
                    item["reason"] = type(exc).__name__
        # A remote issue must retain its live ownership checks, even on recurrence.
        queue.append(item)
    _save(args.out / "followups.json", queue)
    return groups, queue


def sweep(args, state, project, persist, guard):
    groups, queue = maintain(args, state, project, persist, guard)
    source_errors = []
    deferred = 0
    args.issue_versions = {}
    cache = state.setdefault("issues", {})
    batch = {}
    sources = watch.sources(args, project["repository"])
    while True:
        guard()
        try:
            source = next(sources)
        except StopIteration:
            break
        except ERRORS as exc:
            source_errors.append(type(exc).__name__)
            break
        try:
            issue = source[1] if source[0] == "--issue" else None
            version = args.issue_versions.get(issue)
            hit = cache.get(issue, {})
            if (version and hit.get("version") == version and state["polls"] - hit["poll"] < 30
                    and hit["key"] in state["seen"]):
                continue
            frozen = case.parse(["investigate", "--out", str(args.out / "cases"),
                                 "--repo", str(args.repo), "--map", str(args.map), *source])
            report = case.intake(frozen, project)
            key = case.fingerprint(report)
            prior = state["seen"].get(key)
            if prior and not prior["status"].startswith("awaiting_") and prior["status"] != "running":
                if version:
                    cache[issue] = dict(version=version, poll=state["polls"], key=key)
                    persist()
                continue
            if not prior and len(state["seen"]) >= args.limit:
                deferred += 1
                continue
            folder = case.create(frozen)
            data = case.read(folder / "case.json")
            require(data["report"] == report and data["project"] == project, "Intake changed")
            if prior:
                if folder.name != prior["id"]:
                    prior["status"] = "stale"
                    persist()
                    _log(args.out / "events.jsonl", "needs_reconciliation",
                         previous=prior["id"], current=folder.name)
                    continue
            if not prior:
                state["seen"][key] = dict(id=folder.name, status="running")
                persist()
            request = case.parse(["continue", str(folder)])
            result = case.process(request)
            if result["status"] == "awaiting_triage" and args.codex:
                failure = watch.dispatch(result, args.replacements, guard)
                result = dict(status="blocked", reason=failure) if failure else case.process(request)
            if result["status"] == "awaiting_repair":
                state["seen"][key].update(status="awaiting_repair", signal=symptom_signal(folder))
                persist()
            batch[key] = folder, issue, version, result
        except ERRORS as exc:
            if (args.out / "STOP").exists():
                break
            source_errors.append(type(exc).__name__)

    # All new reports get a chance to show the same failure before the first automatic edit.
    leads = hypotheses(state)
    _save(args.out / "hypotheses.json", leads)
    for key, (folder, issue, version, result) in batch.items():
        guard()
        try:
            status = result.get("previous", result)["status"]
            if status == "ready_for_review" or (args.codex and status in
                                                 ({"awaiting_repair", "awaiting_review"} | watch.REWORK)):
                result = watch.handle(args, folder, guard)
            status = result.get("previous", result)["status"]
            if status == "ready_for_review":
                row = admit(args, Path(result["case"]), project)
                if row:
                    state["regressions"][key] = row
            state["seen"][key]["status"] = status
            if version and not status.startswith("awaiting_"):
                cache[issue] = dict(version=version, poll=state["polls"], key=key)
            persist()
            _log(args.out / "events.jsonl", "intake", report=key, status=status)
        except ERRORS as exc:
            if (args.out / "STOP").exists():
                break
            source_errors.append(type(exc).__name__)
    if not (args.out / "STOP").exists():
        groups, queue = maintain(args, state, project, persist, guard)
        leads = hypotheses(state)
        _save(args.out / "hypotheses.json", leads)
        if args.memory or state["regressions"]:
            lessons = memory.recall(args.memory or args.out / ".history.sqlite",
                                    dict(repo=args.repo, kind="maintenance", map_sha256=case.fingerprint(project)))
            _save(args.out / "lessons.json", lessons)
    unresolved = sum(len(g["unverified"]) for g in groups.values())
    blocked = sum(r["status"] in ("blocked", "stale") for r in state["seen"].values())
    status = ("attention" if queue or unresolved or blocked or source_errors or deferred else "observed")
    return dict(status=status, polls=state["polls"], reports=len(state["seen"]), groups=len(groups),
                regressions=len(state["regressions"]), followups=len(queue), unverified=unresolved,
                hypotheses=len(leads), blocked=blocked, deferred=deferred, errors=source_errors)


class Stopped(Exception):
    pass


def run(args):
    args.repo = args.repo.resolve(strict=True)
    if args.memory:
        require(not args.memory.resolve().is_relative_to(args.repo), "Keep memory outside the checkout")
    require(not args.out.is_symlink(), "Private state directory required")
    args.out = args.out.resolve()
    require(not args.out.is_relative_to(args.repo), "Keep maintenance evidence outside the checkout")
    args.out.mkdir(parents=True, exist_ok=True, mode=0o700)
    project = case.read(args.map)
    case.check_map(project)
    if args.inbox:
        args.inbox = args.inbox.resolve()
        args.inbox.mkdir(mode=0o700, parents=True, exist_ok=True)
    state_file = args.out / "maintenance.json"

    def guard():
        if (args.out / "STOP").exists():
            raise Stopped("paused")
        if "deadline" in state and time.time() >= state["deadline"]:
            raise Stopped("deadline_reached")
        require(case.read(args.map) == project, "Application map changed")

    fd = os.open(args.out / "listener.lock", os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        binding = args.out / "maintenance-binding.json"
        require(binding.exists() == state_file.exists(), "Lost maintenance binding or counters")
        settings = dict(repo=str(args.repo), map=case.fingerprint(project), inbox=str(args.inbox),
                        github=args.github, limit=args.limit, max_polls=args.max_polls,
                        reworks=args.reworks, replacements=args.replacements)
        if args.max_seconds:
            settings["max_seconds"] = args.max_seconds
        _bind(binding, settings)
        if state_file.exists():
            state = case.read(state_file)
            require(bool(state.get("deadline")) == bool(args.max_seconds), "Lost deadline")
        else:
            state = dict(seen={}, regressions={}, polls=0)
            if args.max_seconds:
                state["deadline"] = time.time() + args.max_seconds

        def persist():
            _save(state_file, state)

        persist()
        try:
            for tick in range(args.polls):
                if state["polls"] >= args.max_polls:
                    return dict(status="budget_exhausted", polls=state["polls"])
                if tick:
                    for _ in range(args.interval):
                        guard()
                        time.sleep(1)
                guard()
                state["polls"] += 1
                persist()
                try:
                    result = sweep(args, state, project, persist, guard)
                except ERRORS as exc:
                    result = dict(status="blocked", polls=state["polls"], reason=type(exc).__name__)
                _log(args.out / "events.jsonl", "heartbeat", **result)
                _save(args.out / "latest.json", result)
        except Stopped as exc:
            result = dict(status=str(exc), polls=state["polls"])
            _log(args.out / "events.jsonl", "stopped", **result)
            _save(args.out / "latest.json", result)
            return result
    return result


def parse(argv=None):
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for key in ("repo", "map", "out"):
        p.add_argument("--" + key, type=Path, required=True)
    p.add_argument("--memory", type=Path)
    p.add_argument("--inbox", type=Path)
    p.add_argument("--github", action="store_true")
    p.add_argument("--codex", action="store_true")
    p.add_argument("--limit", type=int, default=10, help="Lifetime distinct reports for this directory")
    p.add_argument("--polls", type=int, default=1)
    p.add_argument("--max-polls", type=int, default=1440)
    p.add_argument("--max-seconds", type=int, help="Optional lifetime wall-clock limit, including downtime")
    p.add_argument("--interval", type=int, default=60)
    for key in ("reworks", "replacements"):
        p.add_argument("--" + key, type=int, default=0, choices=range(3))
    p.set_defaults(publish=None)
    args = p.parse_args(argv)
    require((args.github or args.inbox) and 1 <= args.limit <= 100
            and (args.max_seconds is None or 1 <= args.max_seconds <= 2678400)
            and 1 <= args.polls <= args.max_polls <= 44640
            and (30 if args.github else 1) <= args.interval <= 3600, "Invalid sources or polling limits")
    return args


if __name__ == "__main__":
    os.umask(0o077)
    try:
        result = run(parse())
        print(json.dumps(result))
        sys.exit(2 if result["status"] in {"attention", "blocked"} else 0)
    except ERRORS as exc:
        print(json.dumps(dict(status="blocked", reason=str(exc)[:200])), file=sys.stderr)
        sys.exit(1)
