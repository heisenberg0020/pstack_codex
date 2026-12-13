"""Turn untrusted GitHub observations into one bounded Benny report or a review stop."""
from hashlib import sha256
import os
import re
import selectors
import subprocess
import time


def require(condition, message):
    if not condition:
        raise ValueError(message)


def review_packet(target, items, threads):
    """Each unresolved inline comment needs its own current, authorized parent review."""
    eligible, decisions = {}, {}
    superseded = set()
    for item in items:  # GitHub returns reviews in chronological order.
        user = item["user"]["login"].lower()
        state = item["state"]
        require(state in {"COMMENTED", "PENDING", "DISMISSED", "CHANGES_REQUESTED", "APPROVED"},
                "Unknown GitHub review state")
        if state in {"APPROVED", "CHANGES_REQUESTED"}:
            decisions[user] = item
        if state == "APPROVED" and item.get("commit_id") == target["head"]:
            # Keep the parent IDs so unresolved inline threads still stop automation.
            superseded.update(key for key, prior in eligible.items()
                              if prior["user"]["login"].lower() == user)
        if (user not in target["reviewers"] or state not in {"COMMENTED", "CHANGES_REQUESTED"}
                or item["commit_id"] != target["head"]):
            continue
        key = item["id"]
        require(type(key) is int and key > 0 and key not in eligible, "Invalid review identity")
        eligible[key] = item

    def stop(reason):
        return dict(status="review_required", reason=reason, review_ids=sorted(eligible))

    active = {item["id"] for item in decisions.values() if item["state"] == "CHANGES_REQUESTED"}
    if not active.issubset(eligible):
        return stop("unaddressed_objection")
    inline = {}
    for thread in threads:
        comments = thread["comments"]
        if (thread["isOutdated"] is not False or thread["diffSide"] != "RIGHT"
                or type(thread["line"]) is not int or thread["line"] <= 0
                or thread["path"] not in target["project"]["editable"]
                or comments["totalCount"] != 1 or len(comments["nodes"]) != 1):
            return stop("unmapped_or_discussed_thread")
        comment = comments["nodes"][0]
        review_id = (comment.get("pullRequestReview") or {}).get("id")
        parents = [key for key, item in eligible.items() if review_id and item.get("node_id") == review_id]
        if (len(parents) != 1 or parents[0] in inline
                or (comment.get("author") or {}).get("login", "").lower()
                != eligible[parents[0]]["user"]["login"].lower()
                or any((comment.get(k) or {}).get("oid") != target["head"] for k in ("commit", "originalCommit"))):
            return stop("unverified_inline_review")
        body = comment["body"]
        require(isinstance(body, str) and body.strip(), "Empty inline review")
        inline[parents[0]] = dict(thread=thread["id"], comment=comment["id"], body=body.strip(),
                                  path=thread["path"], line=thread["line"])

    reports, sources = set(), []
    for key, item in eligible.items():
        if key in superseded or (item["state"] == "CHANGES_REQUESTED" and key not in active):
            if key in inline:
                return stop("superseded_objection")
            continue
        text = (item["body"] or "").replace("\r\n", "\n").strip()
        if text.partition("\n")[0] == "Poteto regression":
            text = text.partition("\n")[2].strip()
            require(text, "Empty marked review")
        source = dict(review=key, author=item["user"]["login"].lower(), state=item["state"])
        if key in inline:
            details = inline[key]
            text = "\n\n".join(dict.fromkeys(s for s in (text, details["body"]) if s))
            text += f"\n\n{details['path']}:{details['line']}"
            source["inline"] = {k: v for k, v in details.items() if k != "body"}
        if not text:
            if key in active:
                return stop("unspecified_objection")
            continue
        require(len(text) <= 4000 and "\x00" not in text, "Invalid review text")
        reports.add(text)
        sources.append(source)
    if len(reports) > 1:
        return stop("competing_reviews")
    return dict(report=reports.pop(), reviews=sources) if reports else None


LOG_LIMIT = 8 * 1024 * 1024
SECRET = re.compile(r"(?i)(?:password|secret|token|cookie|authorization|api[_ -]?key|private key|"
                    r"bearer\s|github_pat_|gh[pousr]_|sk-[\w-]{12,}|://[^/\s]+@)")
FAILURE = re.compile(r"(?i)(?:\b\w*(?:error|failure)\b|\bfailed\b|^fail:|^E\s+assert|"
                     r"assert(?:ion)?[_ ]?(?:equal|strict)|✖|^not ok |^× )")
DETAIL = re.compile(r"(?i)^(?:expected|actual|received|input|output|assert|message|"
                    r"error|test|location|code|operator|E\s|[+-]\s)")


def job_log(repository, job):
    """Read plain job logs with a byte and time cap. Never use a URL from the check."""
    path = f"repos/{repository}/actions/jobs/{job}/logs"
    command = ["gh", "api", "--hostname", "github.com", "--method", "GET", path]
    deadline = time.monotonic() + 30
    raw = bytearray()
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, env={**os.environ, "GH_PROMPT_DISABLED": "1"}) as process:
        try:
            with selectors.DefaultSelector() as reader:
                reader.register(process.stdout, selectors.EVENT_READ)
                while True:
                    left = deadline - time.monotonic()
                    require(left > 0 and reader.select(left), "Job log read timed out")
                    chunk = os.read(process.stdout.fileno(), 65536)
                    if not chunk:
                        break
                    raw.extend(chunk)
                    require(len(raw) <= LOG_LIMIT, "Job log exceeds 8 MiB")
            require(process.wait(timeout=max(0, deadline - time.monotonic())) == 0,
                    "Unable to read the job log")
        finally:
            if process.poll() is None:
                process.kill()
    return bytes(raw)


def diagnostics(target, raw):
    """Keep mapped source locations, assertions and expected/actual values, never whole logs."""
    project = target["project"]
    name = re.escape(target["repository"].split("/")[1])
    root = rf"(?:file://)?(?:/home/runner/work|/Users/runner/work|[A-Za-z]:/a)/{name}/{name}/"
    paths = "|".join(map(re.escape, project["editable"] + project["support"]))
    location = re.compile(rf"(?<![\w./-])(?:{root}|\./)?({paths})(?=[:(,\"\s]|$)")
    lines = {}
    mapped = set()
    failure = False
    for raw_line in raw.decode("utf-8-sig").splitlines():
        if len(raw_line) > 1500:
            continue
        text = re.sub(r"\x1b\[[0-9;]*m", "", raw_line)
        text = re.sub(r"^\d{4}-\d\d-\d\dT[\d:.]+Z\s*", "", text).strip()
        if (not text or SECRET.search(text) or not text.isprintable()
                or text.startswith(("##[group]", "##[command]", "##[endgroup]", "Run ", "+ ", "$ "))):
            continue
        path = location.search(text.replace("\\", "/"))
        failed = FAILURE.search(text) and "Process completed with exit code" not in text
        if not path and not failed and not DETAIL.search(text):
            continue
        if path:
            mapped.add(path[1])
        failure = failure or bool(failed)
        lines[text] = None
        require(len(lines) <= 60, "Too many CI diagnostics")
    body = "\n".join(lines)
    require(mapped and failure and len(body) <= 4000, "Need bounded failure evidence with a mapped location")
    return body, sorted(mapped)


def ci_packet(target, check, annotations, github):
    number = check["id"]
    project = target["project"]
    mapped = project["editable"] + project["support"]
    reports = [(entry["path"], entry.get("message")) for entry in annotations
               if entry.get("annotation_level") == "failure" and entry.get("path") in mapped]
    if reports:
        require(all(isinstance(m, str) and m.strip() and "\x00" not in m and not SECRET.search(m)
                    for _, m in reports), "Invalid or sensitive CI annotation")
        text = "\n\n".join(dict.fromkeys(f"{msg.strip()}\n{path}" for path, msg in reports))
        require(len(text) <= 4000, "Too many CI annotations")
        return dict(check=number, report=text, paths=sorted({p for p, _ in reports}), source="annotations")

    repository = target["repository"]
    match = re.fullmatch(rf"https://github\.com/{re.escape(repository)}/actions/runs/([1-9]\d*)/job/([1-9]\d*)",
                         check.get("details_url") or "", re.IGNORECASE)
    require(match, "No GitHub Actions job ID on this check")
    run_id, job_id = map(int, match.groups())
    job = github("GET", f"repos/{repository}/actions/jobs/{job_id}")
    require(job["id"] == job_id and job["run_id"] == run_id and job["head_sha"] == target["head"]
            and job["status"] == "completed" and job["conclusion"] == "failure"
            and job["check_run_url"].lower() == f"https://api.github.com/repos/{repository}/check-runs/{number}".lower(),
            "Job does not match the failing check")
    raw = job_log(repository, job_id)
    text, paths = diagnostics(target, raw)
    return dict(check=number, report=text, paths=paths, source="job", job=job_id, run=run_id,
                log_sha256=sha256(raw).hexdigest())
