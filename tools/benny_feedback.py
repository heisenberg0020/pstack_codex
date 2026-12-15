"""Collect local feedback, investigate with Benny and reply only to the original thread."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unicodedata

sys.path.insert(0, str(Path(__file__).resolve().parent))
import benny_case as case
import benny_feedback_media as media
import benny_feedback_reply as replies
from benny_intake import coordinates, normalize
from benny_reason import TEXT, choice, record
import benny_watch


def terms(text):
    s = re.sub(r"[^\w]", "", unicodedata.normalize("NFKC", text).casefold())
    return {s[i:i+2] for i in range(max(1, len(s) - 1))}


def history(args, data, folder):
    repo = data["project"]["repository"]
    for root in dict.fromkeys([folder.parent, *args.history]):
        for path in sorted(root.glob("*/case.json")):
            if (path.parent == folder or path.parent.is_symlink() or path.is_symlink()
                    or not re.fullmatch("[a-f0-9]{64}", path.parent.name)):
                continue
            old = replies.load_case(path.parent)
            if old["project"]["repository"] != repo:
                continue
            result = path.with_name("result.json")
            status = case.read(result)["status"] if result.exists() else "open"
            yield dict(source=old["report"]["source"], case=str(path.parent),
                       status=status, commit=old["commit"]), old["report"]["text"]
    if args.github_history:
        coordinates(repo, 1)
        issues = replies.github("GET", f"repos/{repo}/issues?state=all&sort=updated&direction=desc&per_page=100")
        if not isinstance(issues, list) or len(issues) > 100:
            raise ValueError("Unexpected Issue history")
        for issue in issues:
            if "pull_request" in issue:
                continue
            source = coordinates(repo, issue["number"])
            if issue["html_url"] != source or issue["state"] not in {"open", "closed"}:
                raise ValueError("Unexpected Issue in repository history")
            yield dict(source=source, status=issue["state"]), issue["title"] + "\n" + (issue.get("body") or "")


def similar(args, data, folder):
    text = data["report"]["text"]
    query = terms(text)
    ranked = []
    for info, previous in history(args, data, folder):
        if not previous or info["source"] == data["report"]["source"]:
            continue
        words = terms(previous)
        score = (2 * len(query & words)) / (len(query) + len(words))
        if score >= 0.2 or args.semantic:
            ranked.append((dict(info, dice=round(score, 4)), previous[:2000]))
    ranked.sort(key=lambda item: item[0]["dice"], reverse=True)
    if args.semantic and ranked:
        short = ranked[:8]
        schema = record(matches={"type": "array", "items": record(
            candidate=choice(*map(str, range(len(short)))), reason=TEXT)})
        task = """Select possible reports of the SAME symptom, ordered by relevance.
Compare conditions and observations, not generic words. Indices start at zero."""
        answer = media.ask(folder, task, schema, dict(query=text[:4000], candidates=[s for _, s in short]))
        matches = answer["matches"]
        if len({m["candidate"] for m in matches}) != len(matches):
            raise ValueError("Duplicate semantic match")
        return [dict(short[int(m["candidate"])][0], reason=m["reason"]) for m in matches]
    return [item for item, _ in ranked[:5]]


def read_text(path):
    text = sys.stdin.read(65537) if path == Path("-") else media.load(path, 262144).decode()
    if not text.strip() or len(text) > 65536:
        raise ValueError("Expected 1 to 65536 characters")
    return text


def follow_up(args):
    folder = args.folder.resolve(strict=True)
    data = replies.load_case(folder)
    result = case.read(folder / "result.json")
    if (result["status"] != "needs_info" or case.investigate(folder, data, replay=True) != result
            or (data["issue"] is not None) != args.refresh):
        raise ValueError("Reply to a needs_info case with local input or refresh its original Issue")
    report = data["report"]
    if args.refresh:
        raw, args.refreshed = replies.live(data)
        preview = folder / "reply.preview.json"
        question = case.read(preview) if preview.exists() else {}
        filtered = [c for c in raw["comments"] if not (
            question and c["body"] == question["body"]
            and c["user"].get("id") == question["user_id"] and c["user"]["login"] == question["login"])]
        without_question = dict(raw, comments=filtered, issue=dict(raw["issue"], comments=len(filtered)))
        if (not args.media and not args.vision
                and normalize(json.dumps(without_question), repo=data["project"]["repository"], source="github") == report):
            return None
    else:
        case.unchanged(data)
        args.text = (report["text"] + "\n\nBenny\n" + replies.question(result["reason"])
                     + "\n\n用户补充\n" + read_text(args.input))
    args.source = report["source"]
    args.issue, args.repo = data["issue"], Path(data["repo"])
    args.out, args.map = folder.parent, folder / "followup.map.json"
    args.verify_commit = data["verify"]
    case.save(args.map, data["project"])
    return data.get("attachments", {})


def start(args, prior):
    args.out = args.out.resolve()
    project = case.read(args.map)
    case.check_map(project)
    if args.issue is None:
        if not args.text:
            args.text = read_text(args.input) if args.input else "参见用户提供的附件。"
        args.input = None
        if not args.source:
            args.source = "local://chat/" + case.fingerprint(args.text)
    elif args.action == "start" and args.source:
        raise ValueError("GitHub determines its own source")
    args.event = None
    incoming = case.intake(args, project)
    if incoming != getattr(args, "refreshed", incoming):
        raise RuntimeError("Issue changed during refresh. Re-triage")
    if incoming["gate"] == "open" or (incoming["gate"] == "verify_only" and args.verify_commit):
        items = [*prior.get("items", []), *media.prepare(args.media, args.out / "frames")]
        paths = media.checked_frames(items, args.out / "frames")
        if args.vision and not paths:
            raise ValueError("--vision needs local attachments")
        if items:
            args.attachments = dict(items=items, observations=prior.get("observations", []))
            if args.vision:
                args.attachments["observations"] = [media.observe(args.out, items, paths)]
    folder = case.create(args)
    if replies.load_case(folder)["report"] != incoming:
        raise RuntimeError("Issue changed during intake. Re-triage")
    return folder


def run(args):
    if args.action == "start":
        if not args.input and args.issue is None and not args.media:
            raise ValueError("Start with a local report, media or a GitHub issue")
        folder = start(args, {})
    elif args.action == "reply":
        prior = follow_up(args)
        if prior is None:
            return dict(case=str(args.folder), status="awaiting_reply")
        folder = start(args, prior)
    else:
        folder = args.folder.resolve(strict=True)
    data = replies.load_case(folder)
    frames = media.checked_frames(data.get("attachments", {}).get("items", []), folder.parent / "frames")
    if args.action in {"preview", "send"}:
        return replies.respond(args, folder)
    with (folder / "feedback.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        index = folder / "similar.json"
        if args.action != "continue" and data["report"]["gate"] == "open":
            case.save(index, similar(args, data, folder))
        output = benny_watch.handle(args, folder)
        result = output.get("previous", output)
        if result["status"] == "verified_existing_fix":
            case.process(case.parse(["replay", str(folder)]))
        if result["status"] in replies.REPLIES:
            output["reply"] = replies.draft(data, result, folder)
        output["media"] = [str(path) for path in frames]
        output["similar"] = case.read(index) if index.exists() else []
        return output


def parse(argv):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    verbs = parser.add_subparsers(dest="action", required=True)
    for verb in ("start", "continue", "reply", "preview", "send"):
        sub = verbs.add_parser(verb, allow_abbrev=False)
        if verb != "start":
            sub.add_argument("folder", type=Path)
        if verb == "start":
            sub.add_argument("--source", help="Local thread identifier, local://…")
            sub.add_argument("--out", type=Path, default=case.ROOT / ".evidence/benny")
            sub.add_argument("--repo", type=Path, default=case.ROOT)
            sub.add_argument("--map", type=Path, default=case.ROOT / "examples/feedback/project.json")
            sub.add_argument("--verify-commit")
        if verb in {"start", "reply"}:
            origin = sub.add_mutually_exclusive_group(required=verb == "reply")
            origin.add_argument("--input", type=Path, help="Local UTF-8 text, or - for stdin")
            if verb == "start":
                origin.add_argument("--issue", type=int, help="Read one GitHub issue")
            else:
                origin.add_argument("--refresh", action="store_true", help="Check original Issue for updates")
            sub.add_argument("--media", type=Path, action="append", default=[])
            sub.add_argument("--vision", action="store_true", help="Send sampled frames to a Codex worker")
            sub.add_argument("--history", action="append", type=Path, default=[], help="Extra local cases root")
            sub.add_argument("--github-history", action="store_true", help="Read up to 100 recent GitHub entries")
            sub.add_argument("--semantic", action="store_true", help="Send report excerpts to a Codex worker")
        if verb in {"start", "continue", "reply"}:
            sub.add_argument("--codex", action="store_true", help="Dispatch independent Codex workers")
            sub.set_defaults(publish=None, text=None)
        if verb == "send":
            sub.add_argument("--target", required=True, metavar="OWNER/REPO#N")
            sub.add_argument("--as-login", required=True)
            sub.add_argument("--approve", required=True, help="Approval digest from preview")
    return parser.parse_args(argv)


def main(argv=None):
    os.umask(0o077)
    try:
        result = run(parse(argv))
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, AttributeError, RecursionError,
            case.AwaitingAnswer, subprocess.SubprocessError) as exc:
        print(json.dumps(dict(status="blocked", reason=str(exc)), ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return int(result["status"] == "blocked")


if __name__ == "__main__":
    raise SystemExit(main())
