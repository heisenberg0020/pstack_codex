"""Only send a replayed, fixed-template response to its original GitHub issue."""
import fcntl
import json
import re

import benny_case as case
from benny_draft import github
from benny_intake import coordinates, normalize

REPLIES = {"needs_info", "ready_for_review", "verified_existing_fix"}


def question(reason):
    fields = [
        ("版本|环境|系统|version|environment", "应用版本和运行环境"),
        ("步骤|输入|操作|复现|steps|input|reproduc", "复现步骤和最小输入"),
        ("实际|报错|错误|observed|actual|error", "实际结果或报错"),
        ("预期|期望|expected", "期望看到的结果"),
    ]
    missing = [text for pattern, text in fields if re.search(pattern, reason, re.I)]
    details = "、".join(missing) or "操作步骤、实际结果和期望结果"
    return "为确认问题，能在这里补充" + details + "吗？请先删去账号、密钥和个人信息。"


def draft(data, result, folder=None):
    status = result["status"]
    if status == "needs_info":
        body = question(result["reason"])
    elif status in REPLIES:
        summary = ("本地候选补丁已通过独立复核与重放，仍待审阅，尚未发布。" if status == "ready_for_review"
                   else "指定改动已通过独立复核与重放，仅验证了这个症状。")
        evidence = "原版本两次出现相同症状，修改后两次符合预期。对照结果保持一致，原测试通过。"
        if "performance" in data["project"]:
            if folder is None:
                evidence = "报告输入、对照输入和原测试通过相应验收。"
            elif case.read(folder / "triage.json")["kind"] == "performance":
                count = data["project"]["performance"]["samples"]
                if type(count) is not int or count not in (3, 5, 7, 9):
                    raise ValueError("Invalid performance sample count")
                evidence = (f"配对复测中，两个版本各对报告输入和对照输入运行 {count} 次。"
                            "报告输入的整次命令耗时中位数和加速比达到预设要求，对照耗时未超限。"
                            "两个版本的输出一致，原测试通过。")
        body = f"{summary}{evidence}\n\n本地证据编号 `{result['proof'][:16]}`"
    else:
        raise ValueError("No reply for this outcome")
    target = data["report"]["source"]
    if data["issue"] is not None:
        repo = data["project"]["repository"]
        if target != coordinates(repo, data["issue"]):
            raise ValueError("Report and GitHub issue disagree")
        target = f"{repo}#{data['issue']}"
        marker = case.fingerprint([target, data["report"], data["commit"], status, body])
        body += f"\n\n<!-- benny:{marker} -->"
    return dict(kind="question" if status == "needs_info" else "evidence", target=target, body=body)


def load_case(folder):
    data = case.read(folder / "case.json")
    if case.fingerprint(data) != folder.name:
        raise ValueError("Case identity changed")
    return data


def live(data):
    repo, number = data["project"]["repository"], data["issue"]
    raw = case.fetch_issue(repo, number)
    current = normalize(raw, repo=repo, source="github")
    return json.loads(raw), current


def positive_id(item):
    if type(item.get("id")) is not int or item["id"] < 1:
        raise ValueError("Missing GitHub object identity")
    return item["id"]


def check_target(data, login):
    repo = data["project"]["repository"]
    origin = case.git(data["repo"], "remote", "get-url", "origin").strip().removesuffix(".git")
    if origin not in {f"https://github.com/{repo}", f"git@github.com:{repo}",
                      f"ssh://git@github.com/{repo}"}:
        raise ValueError("Git origin must match the issue repository")
    project = github("GET", f"repos/{repo}")
    actor = github("GET", "user")
    if (project["full_name"] != repo or project["html_url"] != f"https://github.com/{repo}"
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", actor["login"])
            or (login and actor["login"] != login)):
        raise ValueError("GitHub repository or active login mismatch")
    return dict(login=actor["login"], user_id=positive_id(actor), repository_id=positive_id(project))


def receipt(comment, data, preview):
    repo, number = data["project"]["repository"], data["issue"]
    url = coordinates(repo, number) + f"#issuecomment-{positive_id(comment)}"
    if (comment["html_url"] != url or comment["body"] != preview["body"]
            or comment["issue_url"] != f"https://api.github.com/repos/{repo}/issues/{number}"
            or comment["user"]["login"] != preview["login"]
            or positive_id(comment["user"]) != preview["user_id"]):
        raise ValueError("Comment author, destination or content mismatch")
    return dict(url=url, approval=preview["approval"])


def respond(args, folder):
    with (folder / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = load_case(folder)
        result = case.read(folder / "result.json")
        reply = draft(data, result, folder)
        send = args.action == "send"
        saved = folder / "reply.preview.json"
        if send and (data["issue"] is None or args.target != reply["target"]
                     or not args.as_login or not saved.exists()):
            raise ValueError("Need a preview, the original GitHub issue and explicit sender")
        local = dict(case=str(folder), status="reply_preview", reply=reply)
        if data["issue"] is not None:
            actor = check_target(data, args.as_login if send else None)
            raw, current = live(data)
            issue = raw["issue"]
            reply.update(**actor, issue_id=positive_id(issue), reporter_id=positive_id(issue["user"]))
            reply["approval"] = case.fingerprint([folder.name, result, reply])
            if send and (args.approve != reply["approval"] or case.read(saved) != reply):
                raise ValueError("Preview changed or approval is for another case")
            for comment in raw["comments"]:
                if comment.get("body") == reply["body"] and comment["user"]["id"] == actor["user_id"]:
                    proof = receipt(comment, data, reply)
                    case.save(folder / "reply.sent.json", proof)
                    return dict(case=str(folder), status="already_sent", **proof)
            if (current != data["report"] or current["gate"] in {"owned", "ignored"}
                    or issue.get("assignee") or issue.get("assignees") or issue.get("locked")):
                raise ValueError("Issue changed, closed, locked or claimed. Re-triage")
        # Replay without model calls. No untrusted prose from the case enters a POST.
        if (case.git(data["repo"], "rev-parse", "HEAD").strip() != data["commit"]
                or case.investigate(folder, data, replay=True) != result):
            raise ValueError("Baseline or reply evidence changed")
        if not send:
            case.save(saved, reply)
            return local
        case.unchanged(data)
        if actor != check_target(data, args.as_login):
            raise ValueError("GitHub identity changed during replay")
        pending = folder / "reply.started"
        if pending.exists() or (folder / "reply.sent.json").exists():
            raise RuntimeError("Prior comment missing or send outcome unknown. Check GitHub")
        pending.touch(exist_ok=False)
        endpoint = f"repos/{data['project']['repository']}/issues/{data['issue']}/comments"
        posted = github("POST", endpoint, {"body": reply["body"]})
        proof = receipt(posted, data, reply)
        case.save(folder / "reply.sent.json", proof)
        return dict(case=str(folder), status="sent", **proof)
