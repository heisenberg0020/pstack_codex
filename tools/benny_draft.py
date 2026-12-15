"""Preview or publish a reviewed Benny case as a same-repository draft PR."""
import argparse
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import quote, urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))
import benny_case
from benny_intake import coordinates, fetch_issue, normalize
from benny_project import digests, git, replay_patch, snapshot

TITLE = "fix(benny): repair the verified application failure"
BODY = """## Why
A Benny investigation reproduced an application failure twice.

## What changed
Apply the independently reviewed correction.

## Scope
The reviewed editable source files.

## Verification
Replayed the reported failure, a separate control and the original test suite before delivery.
"""


def github(method, path, payload=None):
    command = ["gh", "api", "--hostname", "github.com", "--method", method, path]
    if payload is not None:
        command += ["--input", "-"]
    result = subprocess.run(command, text=True, check=True, capture_output=True, timeout=30,
                            stdin=subprocess.DEVNULL if payload is None else None,
                            input=None if payload is None else json.dumps(payload))
    return json.loads(result.stdout)


def preview(folder, case, result):
    repo, project = case["repo"], case["project"]
    if git(repo, "rev-parse", "HEAD").strip() != case["commit"]:
        raise ValueError("Checkout HEAD moved from the reviewed baseline")
    if git(repo, "--no-optional-locks", "status", "--porcelain", "--",
           *project["editable"], *project["support"]):
        raise ValueError("Mapped files have local changes")
    patch_path = folder / "candidate.patch"
    if patch_path.is_symlink() or not patch_path.is_file() or patch_path.stat().st_size > 16000:
        raise ValueError("Expected a bounded local candidate patch")
    patch = patch_path.read_bytes()
    replayed = benny_case.investigate(folder, case, replay=True)
    if replayed != result or sha256(patch).hexdigest() != result["patch_sha256"]:
        raise ValueError("Fresh replay did not match the recorded patch and verdict")
    original = snapshot(repo, case["commit"], project)
    files = replay_patch(original, patch.decode())
    changed = {path: content for path, content in files.items() if original[path] != content}
    if not changed or changed.keys() - set(project["editable"]) or digests(files) != result["patched_files"]:
        raise ValueError("Patch crossed the reviewed scope")
    return patch, changed


def local_tree(case, patch):
    with TemporaryDirectory(prefix="benny-draft-") as directory:
        subprocess.run(["git", "clone", "--shared", "--no-checkout", "--quiet", "--",
                        case["repo"], directory], check=True, capture_output=True, timeout=30)
        git(directory, "read-tree", case["commit"])
        subprocess.run(["git", "-C", directory, "apply", "--cached", "--whitespace=error", "-"],
                       input=patch, check=True, capture_output=True, timeout=15)
        return git(directory, "write-tree").strip()


def check_issue(case, repository):
    report = case["report"]
    source = report["source"]
    if source.startswith("local://") and case["issue"] is None:
        return
    match = re.fullmatch(rf"https://github\.com/{re.escape(repository)}/issues/([1-9][0-9]*)", source)
    if not match or case["issue"] not in (None, int(match[1])):
        raise ValueError("Report source does not identify a same-repository issue")
    live = normalize(fetch_issue(repository, int(match[1])), repo=repository, source="github")
    if live != report or live["gate"] != "open" or live["refs"]:
        raise ValueError("Issue, ownership or linked changes have changed. Re-triage.")


def publish(case, patch, changed, base, repository, branch):
    repo, baseline = case["repo"], case["commit"]
    origin = git(repo, "remote", "get-url", "origin").strip()
    if origin.removesuffix(".git") not in {f"https://github.com/{repository}",
                                          f"git@github.com:{repository}",
                                          f"ssh://git@github.com/{repository}"}:
        raise ValueError("Checkout origin must match the authorized GitHub repository")
    root = f"repos/{repository}"
    if github("GET", root)["full_name"] != repository:
        raise ValueError("GitHub returned a different repository")
    expected_tree = local_tree(case, patch)
    branch_path = f"{root}/git/matching-refs/heads/{branch}"
    ref = f"refs/heads/{branch}"
    pulls = f"{root}/pulls"
    query = urlencode({"state": "all", "head": f"{repository.split('/')[0]}:{branch}"})
    message = f"{TITLE}\n\nBase: {base}"

    def check_base():
        remote = github("GET", f"{root}/git/ref/heads/{quote(base, safe='')}")
        if remote["ref"] != f"refs/heads/{base}" or remote["object"]["sha"] != baseline:
            raise ValueError("Remote base moved or differs from the replayed baseline")

    def check_head(sha):
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise ValueError("Invalid draft commit ID")
        commit = github("GET", f"{root}/git/commits/{sha}")
        if (commit["sha"] != sha or [parent["sha"] for parent in commit["parents"]] != [baseline]
                or commit["tree"]["sha"] != expected_tree or commit["message"] != message):
            raise ValueError("Draft branch contains a different commit")
        return sha

    def find_head():
        matches = [item for item in github("GET", branch_path) if item["ref"] == ref]
        return check_head(matches[0]["object"]["sha"]) if matches else None

    def receipt(pr, status):
        number = pr["number"]
        if (type(number) is not int or number < 1 or pr["base"]["ref"] != base
                or pr["base"]["repo"]["full_name"] != repository or pr["head"]["ref"] != branch
                or pr["head"]["repo"]["full_name"] != repository
                or pr["html_url"] != f"https://github.com/{repository}/pull/{number}"
                or (status == "draft_created" and pr["draft"] is not True)):
            raise ValueError("GitHub returned a different pull request")
        check_head(pr["head"]["sha"])
        return dict(status=status, url=pr["html_url"], number=number, draft=pr["draft"])

    def existing():
        prs = github("GET", f"{pulls}?{query}")
        if len(prs) > 1:
            raise ValueError("More than one pull request uses the draft branch")
        return receipt(prs[0], "draft_exists") if prs else None

    previous = existing()
    if previous:
        return previous
    check_base()
    check_issue(case, repository)
    head = find_head()
    if head is None:
        entries = [{"path": path, "mode": git(repo, "ls-tree", baseline, "--", path).split()[0],
                    "type": "blob", "content": content} for path, content in changed.items()]
        tree = github("POST", f"{root}/git/trees", {
            "base_tree": git(repo, "rev-parse", baseline + "^{tree}").strip(), "tree": entries})
        if tree["sha"] != expected_tree:
            raise ValueError("GitHub tree differs from the locally applied patch")
        commit = github("POST", f"{root}/git/commits", {
            "message": message, "tree": expected_tree, "parents": [baseline]})
        head = check_head(commit["sha"])
        check_base()
        check_issue(case, repository)
        try:
            github("POST", f"{root}/git/refs", {"ref": ref, "sha": head})
        except subprocess.SubprocessError:
            head = find_head()
            if head is None:
                raise
    if find_head() != head:
        raise ValueError("Draft branch moved before pull request creation")
    check_base()
    check_issue(case, repository)
    try:
        pr = github("POST", pulls, {"title": TITLE, "body": BODY, "head": branch,
                                     "base": base, "draft": True, "maintainer_can_modify": False})
    except subprocess.SubprocessError:
        previous = existing()
        if previous:
            return previous
        raise
    return receipt(pr, "draft_created")


def run(args):
    if type(args.publish) is not bool or (args.publish and not args.repository):
        raise ValueError("Publication requires explicit authority and an authorized repository")
    folder = args.case.resolve(strict=True)
    with (folder / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        case = benny_case.read(folder / "case.json")
        result = benny_case.read(folder / "result.json")
        repository = case["project"]["repository"]
        coordinates(repository, 1)
        if args.repository is not None and args.repository != repository:
            raise ValueError("Authorized repository differs from the case repository")
        if (folder.name != benny_case.fingerprint(case) or result["status"] != "ready_for_review"
                or result["commit"] != case["commit"] or case["verify"] is not None
                or case["report"]["gate"] != "open" or case["report"]["refs"]):
            raise ValueError("Expected an unclaimed case with a reviewed correction")
        if args.base.startswith("-"):
            raise ValueError("Invalid Git base branch")
        git(case["repo"], "check-ref-format", "refs/heads/" + args.base)
        branch = "benny/" + folder.name
        if args.base == branch:
            raise ValueError("Base and draft branches must differ")
        patch, changed = preview(folder, case, result)
        output = dict(case=str(folder), status="draft_preview", repository=repository,
                      base=args.base, branch=branch, commit=case["commit"], files=list(changed),
                      patch_sha256=result["patch_sha256"])
        if args.publish:
            output.update(publish(case, patch, changed, args.base, repository, branch))
        else:
            output.update(title=TITLE, body=BODY)
        return output


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("case", type=Path)
    parser.add_argument("--base", default="main")
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--repository", metavar="OWNER/NAME")
    args = parser.parse_args(argv)
    if args.publish and args.repository is None:
        parser.error("--publish requires --repository OWNER/NAME")
    os.umask(0o077)
    try:
        print(json.dumps(run(args), ensure_ascii=False))
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError,
            benny_case.AwaitingAnswer, subprocess.SubprocessError) as exc:
        print(json.dumps(dict(status="blocked", reason=str(exc)), ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
