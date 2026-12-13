"""Bind untrusted feedback to the operator's thread or read-only GitHub issue."""
import hashlib
import json
import re
import subprocess


def inbox_source(filename):
    if filename in {"", ".", ".."} or "/" in filename or "\x00" in filename:
        raise ValueError("Invalid local source")
    if re.fullmatch(r"[a-zA-Z0-9_.-]{1,154}", filename):
        return "local://inbox/" + filename
    digest = hashlib.sha256(filename.encode("utf-8", "surrogatepass")).hexdigest()
    return "local://inbox-sha256/" + digest


def coordinates(repo, number):
    if (not isinstance(repo, str) or not re.fullmatch(
            r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}/[a-zA-Z0-9_.-]{1,100}", repo)
            or repo.split("/")[1] in {".", ".."} or type(number) is not int or number < 1):
        raise ValueError("Invalid GitHub issue coordinates")
    return f"https://github.com/{repo}/issues/{number}"


def fetch_issue(repo: str, number: int) -> str:
    """GET at most one page each. A full timeline may hide ownership or a fix."""
    expected = coordinates(repo, number)

    def get(suffix):
        command = ["gh", "api", "--hostname", "github.com", "--method", "GET",
                   f"repos/{repo}/issues/{number}{suffix}"]
        response = subprocess.run(command, check=True, capture_output=True, text=True,
                                  stdin=subprocess.DEVNULL, timeout=15)
        return json.loads(response.stdout)

    issue = get("")
    if not isinstance(issue, dict) or issue.get("number") != number or issue.get("html_url") != expected:
        raise ValueError("GitHub returned a different issue")
    comments = get("/comments?per_page=100")
    timeline = get("/timeline?per_page=100")
    if (not isinstance(comments, list) or issue.get("comments") != len(comments)
            or not isinstance(timeline, list) or len(timeline) >= 100):
        raise ValueError("Incomplete issue history")
    return json.dumps({"issue": issue, "comments": comments, "timeline": timeline}, ensure_ascii=False)


def report(source, text, gate, repo, links=()):
    if not isinstance(text, str) or not text.strip() or len(text) > 65536:
        raise ValueError("Expected 1 to 65536 characters of feedback")
    pattern = re.compile(rf"https://github\.com/{re.escape(repo)}/(?:pull/[1-9]\d*|commit/[a-f0-9]{{7,40}})\b",
                         re.IGNORECASE | re.ASCII)
    hints = re.findall(r"\b(?:PR|pull request)\s*#([1-9][0-9]*)\b", text, re.IGNORECASE | re.ASCII)
    refs = pattern.findall(text)
    refs.extend(f"https://github.com/{repo}/pull/{n}" for n in hints)
    refs.extend(url for url in links if pattern.fullmatch(url))
    if refs and gate != "ignored":
        gate = "verify_only"
    return {"source": source, "text": text, "gate": gate, "refs": list(dict.fromkeys(refs))}


def timeline_links(events, repo):
    for event in events:
        if not isinstance(event, dict):
            raise ValueError("Invalid timeline entry")
        if event.get("event") in {"referenced", "closed"} and event.get("commit_id"):
            yield f"https://github.com/{repo}/commit/{event['commit_id']}"
        if event.get("event") == "cross-referenced":
            source = event.get("source", {}).get("issue", {})
            if "pull_request" in source:
                yield source["pull_request"].get("html_url") or source["html_url"]


def author(item):
    user = item.get("user") or {}
    login = user.get("login", "unknown")
    bot = user.get("type") == "Bot" or login.endswith("[bot]")
    return f"{'bot' if bot else 'user'} {login}"


def github_report(data, repo):
    wrapped = "issue" in data
    issue = data["issue"] if wrapped else data
    number = issue["number"]
    source = coordinates(repo, number)
    api_url = f"https://api.github.com/repos/{repo}/issues/{number}"
    is_pr = "pull_request" in issue
    url = issue["html_url"]
    if (issue.get("url", api_url) != api_url
            or (url != source and not (is_pr and url == f"https://github.com/{repo}/pull/{number}"))):
        raise ValueError("Issue URL does not match repository and number")
    if "repository" in data and data["repository"]["full_name"] != repo:
        raise ValueError("Unexpected GitHub repository")

    active = data.get("action", "opened") in {"opened", "edited", "reopened"}
    if is_pr or issue["state"] != "open" or not active:
        return {"source": url, "text": "", "gate": "ignored", "refs": []}

    if not isinstance(issue.get("labels", []), list):
        raise ValueError("Invalid issue labels")
    labels = {(label if isinstance(label, str) else label["name"]).casefold()
              for label in issue.get("labels", [])}
    gate = "open"
    if "existing-fix" in labels:
        gate = "verify_only"
    elif issue.get("assignee") or issue.get("assignees") or "fix-in-progress" in labels:
        gate = "owned"

    comments = data.get("comments", []) if wrapped else []
    count = issue.get("comments", len(comments))
    if not isinstance(comments, list) or type(count) is not int or count != len(comments):
        raise ValueError("Incomplete comments. Supply a full snapshot or fetch the live issue")
    fields = [issue.get("title") or "", issue.get("body") or ""]
    link = re.compile(re.escape(source) + r"#issuecomment-[0-9]+")
    for comment in comments:
        if (comment.get("issue_url", api_url) != api_url
                or "html_url" in comment and not link.fullmatch(comment["html_url"])):
            raise ValueError("Comment belongs to a different issue")
        fields.extend([author(comment), comment.get("body") or ""])
    if not any(line.strip() for line in fields):
        raise ValueError("Empty GitHub issue")
    text = "\n\n".join([author(issue), *fields])
    return report(source, text, gate, repo, timeline_links(data.get("timeline", []), repo))


def normalize(text: str, *, repo: str, source: str) -> dict:
    if not isinstance(source, str) or not isinstance(text, str):
        raise ValueError("Expected text and a source identifier")
    if source != "github":
        if (not re.fullmatch(r"local://[a-zA-Z0-9_./-]{1,160}", source)
                or any(part in {"", ".", ".."} for part in source[8:].split("/"))):
            raise ValueError("Invalid local source")
        return report(source, text, "open", repo)
    try:
        return github_report(json.loads(text), repo)
    except (KeyError, TypeError, AttributeError, RecursionError) as exc:
        raise ValueError("Malformed GitHub issue") from exc
