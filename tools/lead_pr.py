"""Observe one GitHub PR head and optionally prepare a local Benny candidate."""
import argparse
from datetime import UTC, datetime
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import benny_case as case
import benny_watch
from benny_intake import coordinates
from lead_ci import InspectionError, SHA, inspect_pr


class MonitorError(RuntimeError):
    """The monitor or a local work precondition is blocked."""


def _save(path, value):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(value, file, ensure_ascii=False, indent=2)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def _bind(path, value):
    if path.is_symlink():
        raise MonitorError("Expected a local monitor binding file")
    if path.exists():
        if case.read(path) != value:
            raise MonitorError(f"Monitor directory already has a different {path.stem} binding")
    else:
        _save(path, value)


def _log(path, phase, **fields):
    descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "a", encoding="utf-8") as file:
        json.dump(dict(phase=phase, observed_at=datetime.now(UTC).isoformat(), **fields), file)
        file.write("\n")
        file.flush()
        os.fsync(file.fileno())


def private_output(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or path.stat().st_mode & 0o077:
        raise ValueError("Use a private PR evidence directory (0700)")


def _read_report(path):
    if path.is_symlink() or not path.is_file():
        raise MonitorError("Expected a local failure report file")
    with path.open("rb") as file:
        raw = file.read(65537)
    if len(raw) > 65536:
        raise MonitorError("Failure report exceeds 64 KiB")
    text = raw.decode("utf-8")
    if not text.strip():
        raise MonitorError("Failure report is empty")
    return text


def _repair(args, out, target, observe, *, expected_state="failed"):
    if not args.codex:
        raise MonitorError("Local repair requires explicit Codex authorization")
    repo = args.repo.resolve(strict=True)
    project = case.read(args.map)

    def guard():
        remote = observe("repair_guard")
        if remote["state"] != expected_state or remote["head"] != target["head"] or remote.get("action_required"):
            raise MonitorError("PR is no longer failing at the locked head" if expected_state == "failed"
                               else "PR review is no longer current at the locked head")
        current_map = case.read(args.map)
        case.check_map(current_map)
        if current_map["repository"].lower() != target["repository"] or current_map != project:
            raise MonitorError("The project map changed or belongs to another repository")
        if (Path(case.git(repo, "rev-parse", "--show-toplevel").strip()).resolve() != repo
                or case.git(repo, "rev-parse", "HEAD").strip() != target["head"]):
            raise MonitorError("Local Git checkout does not match the locked head")

    guard()
    text = _read_report(args.failure_report)
    _bind(out / "repair.json", dict(repo=str(repo), project=case.fingerprint(project),
                                    report=case.fingerprint(text)))
    cases = out / "cases"
    if cases.is_symlink():
        raise MonitorError("Expected a local cases directory")
    source = f"local://lead-pr/{target['pr']}/{target['head']}"
    frozen = case.parse(["investigate", f"--text={text}", "--source", source,
                         "--out", str(cases), "--map", str(args.map), "--repo", str(repo)])
    folder = case.create(frozen, target_pr=target["pr"])
    packet = case.read(folder / "case.json")
    pr_url = f"https://github.com/{project['repository']}/pull/{target['pr']}"
    if (folder.resolve().parent != cases or packet["repo"] != str(repo)
            or packet["commit"] != target["head"] or packet["project"] != project
            or packet["report"]["target_pr"] != pr_url
            or packet["report"]["source"] != source or packet["report"]["text"] != text):
        raise MonitorError("Frozen Benny case does not match the authorized repair")
    guard()
    worker = argparse.Namespace(codex=True, publish=None, reworks=args.reworks,
                                revise_review=getattr(args, "revise_review", False),
                                replacements=args.replacements)
    result = benny_watch.handle(worker, folder, guard=guard)
    result_folder = Path(result["case"]).resolve(strict=True)
    if not result_folder.is_relative_to(cases):
        raise MonitorError("Benny returned a case outside the monitor directory")
    local = dict(status=result["status"], case=str(result_folder.relative_to(out)),
                 proposal_recheck=None)
    verdict = result
    if local["status"] == "duplicate":
        verdict = result["previous"]
        local["previous_status"] = verdict["status"]
    if verdict["status"] == "ready_for_review":
        proof = result_folder / "replayed.json"
        if proof.is_symlink() or not proof.is_file() or case.read(proof) != {"proof": verdict["proof"]}:
            raise MonitorError("Benny proposal replay proof does not match")
        local["proposal_recheck"] = "passed"
    elif local["status"] == "blocked":
        local.update(reason=result.get("reason"), stage=result.get("stage"))
    _save(out / "local_result.json", local)
    return local


def run(args):
    target = dict(repository=args.repository.lower(), pr=args.pr, head=args.head.lower())
    if getattr(args, "run_id", None) is not None:
        target["run_id"] = args.run_id
    if args.out.is_symlink():
        raise MonitorError("Expected a local monitor directory")
    out = args.out.resolve()
    private_output(out)
    descriptor = os.open(out / "monitor.lock", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise MonitorError("Monitor directory is already in use") from None
        binding = out / "target.json"
        if not binding.exists() and any(entry.name != "monitor.lock" for entry in out.iterdir()):
            raise MonitorError("Select a new or previously bound monitor directory")
        _bind(binding, target)

        latest = None

        def observe(phase):
            nonlocal latest
            try:
                flags = {"inspect_draft": True} if args.inspect_draft else {}
                if "run_id" in target:
                    flags["run_id"] = target["run_id"]
                latest = inspect_pr(target["repository"], target["pr"], target["head"], **flags)
            except InspectionError:
                _log(out / "observations.jsonl", phase, error="github_query_failed")
                raise
            _log(out / "observations.jsonl", phase, observation=latest)
            return latest

        for tick in range(args.polls):
            if tick:
                remaining = args.interval
                while remaining:
                    delay = min(remaining, 60)
                    time.sleep(delay)
                    remaining -= delay
            if observe("poll")["state"] != "pending":
                break
        local = None
        if latest["state"] == "failed" and not latest.get("action_required") and args.failure_report is not None:
            local = _repair(args, out, target, observe)
        return dict(target=target, observation=latest, local=local)


def parse(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--repository", required=True, metavar="OWNER/REPO")
    parser.add_argument("--pr", required=True, type=int)
    parser.add_argument("--head", required=True, metavar="SHA")
    parser.add_argument("--run-id", type=int, help="Also observe one Actions workflow run at the same head")
    parser.add_argument("--out", required=True, type=Path, metavar="NEW_OR_RESUME_DIR")
    parser.add_argument("--polls", default=1, type=int)
    parser.add_argument("--interval", default=60, type=int)
    parser.add_argument("--failure-report", type=Path)
    parser.add_argument("--inspect-draft", action="store_true",
                        help="Inspect CI for a draft without treating it as mergeable")
    parser.add_argument("--map", type=Path)
    parser.add_argument("--repo", type=Path)
    parser.add_argument("--codex", action="store_true")
    parser.add_argument("--reworks", default=0, type=int, choices=range(3))
    parser.add_argument("--replacements", default=0, type=int, choices=range(3))
    args = parser.parse_args(argv)
    try:
        coordinates(args.repository, args.pr)
    except ValueError:
        parser.error("Provide a GitHub owner/repo and a positive PR number")
    if not SHA.fullmatch(args.head) or args.pr > 2_147_483_647:
        parser.error("Use a full GitHub commit SHA and a valid PR number")
    if args.run_id is not None and args.run_id < 1:
        parser.error("Use a positive workflow run ID")
    if not 1 <= args.polls <= 1440 or args.interval < 30:
        parser.error("Use 1–1440 polls and an interval of at least 30 seconds")
    repair = (args.failure_report is not None, args.map is not None, args.repo is not None, args.codex)
    if not all(repair) and (any(repair) or args.reworks or args.replacements):
        parser.error("Local repair requires --failure-report, --map, --repo and --codex")
    return args


def main(argv=None):
    args = parse(argv)
    try:
        result = run(args)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.SubprocessError) as error:
        reason = str(error) if isinstance(error, (InspectionError, MonitorError)) else "Monitor operation failed"
        print(json.dumps(dict(status="error", reason=reason)), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
