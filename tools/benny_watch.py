"""Bounded inbox and GitHub Issue listener for a trusted Benny checkout."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import benny_case as case
from benny_intake import coordinates, inbox_source
from benny_reason import MAX_ANSWER_BYTES, read_answer


def issues(repository, versions=None):
    coordinates(repository, 1)
    result = subprocess.run(["gh", "api", "--hostname", "github.com", "--method", "GET",
                             f"repos/{repository}/issues?state=open&labels=benny&per_page=100"],
                            stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=20)
    items = json.loads(result.stdout)
    if not isinstance(items, list) or len(items) >= 100:
        raise ValueError("Issue window incomplete")
    for item in items:
        if "pull_request" not in item:
            coordinates(repository, item["number"])
            if versions is not None and item.get("updated_at"):
                versions[str(item["number"])] = case.fingerprint(item)
            yield ["--issue", str(item["number"])]


def sources(args, repository):
    if args.inbox:
        for p in sorted(args.inbox.glob("*.txt")):
            if p.is_file() and not p.is_symlink() and 0 < p.stat().st_size <= 65536:
                yield ["--input", str(p), "--source", inbox_source(p.name)]
    if args.github:
        versions = getattr(args, "issue_versions", None)
        yield from issues(repository) if versions is None else issues(repository, versions)


def worker(request, response, *, images=(), max_bytes=MAX_ANSWER_BYTES):
    packet = case.read(request)
    with TemporaryDirectory(prefix="benny-worker-") as tmp:
        schema, answer = Path(tmp) / "schema.json", Path(tmp) / "answer.json"
        case.save(schema, packet["schema"])
        command = ["codex", "exec", "--ignore-user-config", "--ephemeral",
                   "--skip-git-repo-check", "--sandbox", "read-only",
                   "--disable", "shell_tool", "--disable", "plugins", "--disable", "multi_agent",
                   *(arg for path in images for arg in ("--image", str(path))),
                   "-c", 'web_search="disabled"', "--output-schema", str(schema),
                   "--output-last-message", str(answer), "-"]
        subprocess.run(command, cwd=tmp, input=json.dumps(packet, ensure_ascii=False),
                       text=True, capture_output=True, timeout=180, check=True)
        data = read_answer(answer, packet, max_bytes=max_bytes)
        with response.open("x", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))


REWORK = {"fix_failed", "regression"}


def dispatch(result, replacements, guard):
    """Reserve each attempt on disk. Only a known worker exit can free the next slot."""
    stage = result["status"].removeprefix("awaiting_")
    folder = Path(result["case"])
    for index in range(replacements + 1):
        stem = stage if index == 0 else f"{stage}.{index}"
        marker, failed = folder / (stem + ".started"), folder / (stem + ".failed")
        if marker.exists():
            if not failed.exists():
                return "worker_exit_unknown"
            continue
        guard()
        case.unchanged(case.read(folder / "case.json"))
        marker.touch(exist_ok=False)
        try:
            worker(Path(result["request"]), Path(result["response"]))
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError, ValueError) as exc:
            # subprocess.run has killed/waited for a timed-out child. Never repeat a write.
            if Path(result["response"]).exists():
                raise
            case.save(failed, {"worker": stage, "reason": type(exc).__name__})
            continue
        return None
    return "worker_budget_exhausted"


def next_attempt(root, previous, index, *, revise_review=False):
    """Keep the same report and triage. Each proposal has separate replayable evidence."""
    folder = root.parent / "reworks" / str(index) / root.name
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    failed = case.read(previous / "result.json")
    rejected = revise_review and failed["status"] == "rejected"
    if (failed["status"] not in REWORK and not rejected) or case.read(root / "case.json")["verify"]:
        raise ValueError("Only an unsuccessful local repair may be reworked")
    history = dict(status=failed["status"], proposal=case.read(previous / "repair.json"),
                   after=case.read(previous / "after.json"))
    if (previous / "previous.json").exists():
        earlier = case.read(previous / "previous.json")
        if "objection" in earlier:
            history["rejections"] = [*earlier.get("rejections", []), {
                "proposal": earlier["proposal"], "objection": earlier["objection"]}]
    if rejected:
        review = case.read(previous / "review.json")
        if (review["decision"] != "reject" or not review["evidence"].strip()
                or failed["reason"] != review["evidence"]):
            raise ValueError("Missing review objection")
        history["objection"] = review
    for name in ("case.json", "triage.request.json", "triage.json", "previous.json"):
        value = history if name == "previous.json" else case.read(root / name)
        target = folder / name
        if not target.exists():
            case.save(target, value)
        elif case.read(target) != value:
            raise ValueError("Rework history changed")
    return folder


def handle(args, folder, guard=lambda: None):
    root = folder
    reworks = getattr(args, "reworks", 0) if args.codex else 0
    replacements = getattr(args, "replacements", 0)
    revise_review = getattr(args, "revise_review", False)
    for index in range(reworks + 1):
        result = case.process(case.parse(["continue", str(folder)]))
        while result["status"].startswith("awaiting_") and args.codex:
            failure = dispatch(result, replacements, guard)
            if failure:
                return dict(status="blocked", reason=failure, stage=result["status"], case=str(folder))
            result = case.process(case.parse(["continue", str(folder)]))
        status = result.get("previous", result)["status"]
        if index == reworks or (status not in REWORK and not (revise_review and status == "rejected")):
            break
        folder = next_attempt(root, folder, index + 1, revise_review=revise_review)
    if status == "ready_for_review":
        replay = case.process(case.parse(["replay", str(folder)]))
        guard()
        case.save(folder / "replayed.json", {"proof": replay["original"]["proof"]})
    if result["status"] == "ready_for_review" and args.publish and not (folder / "draft.json").exists():
        import benny_draft
        pending = folder / "publish.started"
        pending.touch(exist_ok=False)
        draft = benny_draft.run(argparse.Namespace(case=folder, base=args.base, publish=True,
                                                 repository=args.publish))
        case.save(folder / "draft.json", draft)
        return draft
    return result


def finished(root, reworks):
    folder = root
    for index in range(reworks + 1):
        result = folder / "result.json"
        if not result.exists():
            return False
        verdict = case.read(result)
        if verdict["status"] == "ready_for_review":
            proof = folder / "replayed.json"
            return proof.is_file() and case.read(proof) == {"proof": verdict["proof"]}
        if verdict["status"] not in REWORK:
            return True
        folder = root.parent / "reworks" / str(index + 1) / root.name
    return True


def watch(args):
    project = case.read(args.map)
    case.check_map(project)
    repository = project["repository"]
    if args.publish and args.publish != repository:
        raise ValueError("Authorized publication target does not match project")
    args.out.mkdir(mode=0o700, parents=True, exist_ok=True)
    if args.inbox:
        args.inbox.mkdir(mode=0o700, parents=True, exist_ok=True)
    seen = set()
    blocked = False
    with (args.out / "listener.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for tick in range(args.polls):
            if tick:
                time.sleep(args.interval)
            for source in sources(args, repository):
                try:
                    frozen = case.parse(["investigate", "--out", str(args.out / "cases"),
                                         "--repo", str(args.repo), "--map", str(args.map), *source])
                    folder = case.create(frozen)
                    if folder in seen or finished(folder, getattr(args, "reworks", 0)):
                        continue
                    seen.add(folder)
                    result = handle(args, folder)
                except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
                    result = dict(status="blocked", reason=type(exc).__name__, source=source[-1])
                blocked |= result["status"] == "blocked"
                print(json.dumps(result, ensure_ascii=False), flush=True)
                if len(seen) >= args.limit:
                    return blocked
    return blocked


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--inbox", type=Path)
    parser.add_argument("--github", action="store_true", help="Read open Issues with the benny label")
    parser.add_argument("--out", type=Path, default=case.ROOT / ".evidence/watch")
    parser.add_argument("--repo", type=Path, default=case.ROOT)
    parser.add_argument("--map", type=Path, default=case.ROOT / "examples/feedback/project.json")
    parser.add_argument("--polls", type=int, default=1)
    parser.add_argument("--interval", type=int, default=60)
    parser.add_argument("--limit", type=int, default=1)
    parser.add_argument("--codex", action="store_true", help="Run a fresh Codex CLI worker per stage")
    parser.add_argument("--reworks", type=int, choices=range(3), default=0,
                        help="Extra repair rounds per case after a failed local check")
    parser.add_argument("--replacements", type=int, choices=range(3), default=0,
                        help="Extra workers per stage after a known failure or timeout")
    parser.add_argument("--publish", metavar="OWNER/REPO", help="Publish reviewed cases as drafts")
    parser.add_argument("--base", default="main")
    args = parser.parse_args()
    if (args.publish or args.reworks or args.replacements) and not args.codex:
        parser.error("Automatic drafts and extra workers require --codex")
    if not (args.inbox or args.github) or not (1 <= args.polls <= 1440 and
            1 <= args.limit <= 100 and args.interval >= (30 if args.github else 1)):
        parser.error("Select a source and bounded polling interval, polls and limit")
    os.umask(0o077)
    try:
        if watch(args):
            return 1
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(json.dumps(dict(status="blocked", reason=str(exc))), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
