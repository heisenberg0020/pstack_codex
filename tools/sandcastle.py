"""Verify QA, promote a local artifact, or authorize one GitHub release."""
import argparse
import fcntl
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile

QA = Path(__file__).resolve().with_name("project_qa.py")
SHA = re.compile("[a-f0-9]{40}")
VERSION = re.compile(r"v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")
REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*")


class Pause(Exception):
    """An objection explicitly stops the release."""


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def write(path, data):
    with path.open("x", encoding="utf-8") as f:
        json.dump(data, f, sort_keys=True, indent=2, ensure_ascii=False)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())


def digest(path):
    require(path.is_file() and not path.is_symlink(), f"Expected regular file: {path.name}")
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def git(target, *args, stdout=subprocess.PIPE):
    env = dict(PATH=os.environ["PATH"], GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1",
               GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0")
    result = subprocess.run(["git", *args], env=env, cwd=target["repo"], stdin=subprocess.DEVNULL,
                            check=True, stdout=stdout, stderr=subprocess.PIPE, timeout=60)
    return result.stdout.decode().strip() if result.stdout is not None else None


def github_get(path):
    raw = subprocess.run(["gh", "api", "--hostname", "github.com", "--method", "GET", path],
                         stdin=subprocess.DEVNULL, capture_output=True, timeout=30, check=True)
    return json.loads(raw.stdout)


def verify_merge(target):
    repo, pr, commit = target["repository"], target["pr"], target["commit"]
    require(REPOSITORY.fullmatch(repo) and type(pr) is int and pr > 0, "Invalid GitHub target")
    origin = git(target, "remote", "get-url", "origin").removesuffix(".git")
    require(origin in (f"https://github.com/{repo}", f"git@github.com:{repo}",
                       f"ssh://git@github.com/{repo}"), "Checkout origin differs from the GitHub target")
    pull = github_get(f"repos/{repo}/pulls/{pr}")
    require(pull["number"] == pr and pull["base"]["repo"]["full_name"] == repo
            and pull["base"]["ref"] == "main" and pull["draft"] is False and pull["merged"] is True
            and pull["merge_commit_sha"] == commit, "PR did not merge into main at this commit")
    main = github_get(f"repos/{repo}/git/ref/heads/main")
    require(main["ref"] == "refs/heads/main" and main["object"]["sha"] == commit,
            "GitHub main moved")


def unique_fields(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), "Ambiguous review fields")
    return data


def check_review(target):
    review = Path(target["review"])
    require(review.is_file() and not review.is_symlink(), "Expected a regular local review file")
    data = json.loads(review.read_bytes(), object_pairs_hook=unique_fields)
    require(isinstance(data, dict) and data.keys() == {"commit", "version", "objections"}
            and data["commit"] == target["commit"] and data["version"] == target["version"]
            and isinstance(data["objections"], list), "Missing or stale review for this release")
    if data["objections"]:
        raise Pause("Contributor objections are open")


def guard(target):
    commit, version = target["commit"], target["version"]
    require(SHA.fullmatch(commit) and VERSION.fullmatch(version), "Use a full SHA and vMAJOR.MINOR.PATCH")
    require((target["repository"] is None) == (target["pr"] is None), "Specify both --repository and --pr")
    check_review(target)
    require(Path(git(target, "rev-parse", "--show-toplevel")).resolve() == Path(target["repo"]),
            "Use the checkout root")
    require(git(target, "rev-parse", "HEAD") == commit, "Local HEAD moved")
    require(not git(target, "tag", "--list", version), "Version already tagged locally")
    if target["repository"] is not None:
        verify_merge(target)
        check_review(target)
        require(git(target, "rev-parse", "HEAD") == commit, "Local HEAD moved")


def archive(target, stream):
    git(target, "archive", "--format=tar", target["commit"], stdout=stream)
    stream.seek(0)
    return file_digest(stream, "sha256").hexdigest()


def check_evidence(out, target):
    require(json.loads((out / "target.json").read_bytes()) == target, "Release target changed")
    folder = out / "qa"
    require(folder.is_dir() and not folder.is_symlink(), "Missing QA evidence")
    report = folder / "report.json"
    result = json.loads(report.read_bytes())
    require(result["status"] == "passed" and result["commit"] == target["commit"]
            and result["map_sha256"] == digest(folder / "map.json")
            and result["checks"] and all(c["status"] == "passed" for c in result["checks"]),
            "QA evidence does not match this release")
    for name, expected in result["artifacts"].items():
        require(Path(name).name == name and digest(folder / name) == expected, "QA artifact changed")
    return digest(report)


def actions(checks, field):
    return [entry for check in checks for entry in check.get(field, [])]


def recheck(args, target, expected_map):
    if args.retry_from is None:
        require(not args.regression_sha256, "Missing --retry-from")
        return []
    old = args.retry_from / "regression.json"
    require(digest(old) == args.regression_sha256, "Verify the prior regression SHA256")
    previous = json.loads(old.read_bytes())
    prior = previous["target"]
    require(previous["status"] == "regression" and previous["map_sha256"] == expected_map
            and all(target[k] == prior[k] for k in ("repo", "repository", "version"))
            and SHA.fullmatch(prior["commit"]) and prior["commit"] != args.commit,
            "Retry a new revision of the same release with the original QA plan")
    git(target, "merge-base", "--is-ancestor", prior["commit"], args.commit)
    return previous["recheck_paths"]


def prepare(args):
    target = dict(repo=str(args.repo.resolve(strict=True)), commit=args.commit, version=args.version,
                  review=str(args.review.absolute()), repository=args.repository, pr=args.pr)
    out = args.out.absolute()
    out.mkdir(parents=True, mode=0o700, exist_ok=False)
    write(out / "target.json", target)
    guard(target)
    expected_map = digest(args.map)
    previous = recheck(args, target, expected_map)
    command = [sys.executable, "-IB", str(QA), "--repo", target["repo"], "--commit", args.commit,
               "--map", str(args.map), "--out", str(out / "qa")]
    result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True)
    report = json.loads(result.stdout)
    require(report == json.loads((out / "qa/report.json").read_bytes())
            and report["map_sha256"] == expected_map, "QA input or report changed")
    if result.returncode == 2:
        raise ValueError(f"QA unavailable: {report['error']}")
    require(report["commit"] == args.commit, "QA commit mismatch")
    if result.returncode == 1 and report["status"] == "failed":
        findings = actions(report["checks"], "findings")
        for finding in findings:
            identity = {"path": finding["path"], "button": finding.get("button")}
            if identity not in previous:
                previous.append(identity)
        detail = dict(status="regression", commit=args.commit, version=args.version,
                      target=target, findings=findings, map_sha256=expected_map,
                      recheck_paths=previous,
                      error=report["error"], checks=report["checks"], evidence="qa/report.json",
                      replay=command[:-3] + [str(out / "qa/map.json"), "--out", "NEW_DIRECTORY"])
        write(out / "regression.json", detail)
        paths = "".join(f"复现 {f['path']} {f.get('button', '')}，证据 qa/{f['screenshot']}\n"
                        for f in findings)
        message = (
            f"候选 {args.version}（{args.commit}）未通过验收。\n"
            f"错误为 {report['error']}。见 qa/report.json 和 regression.json。\n"
            f"{paths}"
            "在可信副本上用同一配置复现，定位失败并给出修复建议。未经授权不改动发布目标。\n")
        (out / "report.txt").write_text(message)
        (out / "inbox").mkdir(mode=0o700)
        inbox = f"inbox/regression-{args.commit[:12]}.txt"
        (out / inbox).write_text(message[:65536])
        guard(target)
        return dict(status="regression", dispatch="regression.json", report="report.txt",
                    inbox=inbox, regression_sha256=digest(out / "regression.json"))
    require(result.returncode == 0, "Unexpected QA exit code")
    visits = actions(report["checks"], "visits")
    require(all(any(v["path"] == f["path"] and v.get("button") == f.get("button") for v in visits)
                for f in previous), "Prior failing browser path was not exercised")
    qa_sha256 = check_evidence(out, target)
    with (out / "source.tar").open("x+b") as stream:
        source_sha256 = archive(target, stream)
    guard(target)
    manifest = dict(target=target, qa_sha256=qa_sha256, source_sha256=source_sha256,
                    map_sha256=expected_map)
    if args.retry_from:
        manifest["resolved_regression_sha256"] = args.regression_sha256
    write(out / "candidate.json", manifest)
    return dict(status="ready_for_review", digest=digest(out / "candidate.json"), **manifest)


def approved(args):
    out = args.out
    require(not out.is_symlink(), "Expected a real candidate directory")
    candidate = out / "candidate.json"
    raw = candidate.read_bytes()
    require(not candidate.is_symlink() and sha256(raw).hexdigest() == args.confirm,
            "Explicit approval must match the exact candidate digest")
    manifest = json.loads(raw)
    target = manifest["target"]
    require(check_evidence(out, target) == manifest["qa_sha256"]
            and digest(out / "qa/map.json") == manifest["map_sha256"], "QA evidence changed")
    require(digest(out / "source.tar") == manifest["source_sha256"], "Archive digest mismatch")
    with TemporaryFile() as f:
        require(archive(target, f) == manifest["source_sha256"], "Archive differs from fixed commit")
    return manifest


def simulate(args):
    manifest = approved(args)
    target = manifest["target"]
    receipt = args.out / "simulation.json"
    if receipt.exists() or receipt.is_symlink():
        return dict(status="already_attempted", digest=args.confirm)
    guard(target)
    result = dict(status="simulated", digest=args.confirm, version=target["version"],
                  commit=target["commit"], source_sha256=manifest["source_sha256"],
                  published=False)
    try:
        write(receipt, result)
    except FileExistsError:
        return dict(status="already_attempted", digest=args.confirm)
    return result


def ensure_remote_state(target, *, tagged):
    root = f"repos/{target['repository']}"
    version = target["version"]
    # Include draft releases. A missing or malformed response is never absence.
    pages = subprocess.run(["gh", "api", "--hostname", "github.com", "--method", "GET",
                            f"{root}/releases?per_page=100", "--paginate", "--slurp"],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=True)
    releases = json.loads(pages.stdout)
    require(isinstance(releases, list) and releases and all(isinstance(p, list) for p in releases)
            and all(isinstance(r["tag_name"], str) and r["tag_name"] != version
                    for page in releases for r in page), "Existing release or incomplete release list")
    refs = github_get(f"{root}/git/matching-refs/tags/{version}")
    require(isinstance(refs, list), "Invalid remote tag inventory")
    matches = [r for r in refs if r["ref"] == f"refs/tags/{version}"]
    if not tagged:
        require(not matches, "Remote tag already exists")
    else:
        require(len(matches) == 1 and matches[0]["object"]["type"] == "commit"
                and matches[0]["object"]["sha"] == target["commit"], "Remote tag is missing or moved")


def check_tag(target):
    version = target["version"]
    ref = github_get(f"repos/{target['repository']}/git/ref/tags/{version}")
    require(ref["ref"] == f"refs/tags/{version}" and ref["object"]["type"] == "commit"
            and ref["object"]["sha"] == target["commit"], "Exact tag does not point to the reviewed commit")


def github_create(path, data):
    response = subprocess.run(["gh", "api", "--hostname", "github.com", "--method", "POST",
                               path, "--input", "-"], input=json.dumps(data).encode(),
                              capture_output=True, timeout=60, check=True)
    return json.loads(response.stdout)


def publish(args):
    out = args.out
    manifest = approved(args)
    target = manifest["target"]
    require(target["repository"] == args.repository and target["pr"] is not None,
            "Publication requires the exact reviewed repository and a merged PR")
    root = f"repos/{args.repository}"
    version, commit = target["version"], target["commit"]
    stable = args.stable_version is not None
    require(not stable or args.stable_version == version, "Wrong version for stable release")
    intent = out / "tag-intent.json"
    attempted = dict(status="already_attempted", digest=args.confirm)
    if intent.exists() or intent.is_symlink():
        return attempted

    def before_create(tagged):
        guard(target)
        ensure_remote_state(target, tagged=tagged)
        guard(target)
        require(digest(out / "candidate.json") == args.confirm, "Candidate changed during release")

    before_create(False)
    tag = dict(ref=f"refs/tags/{version}", sha=commit)
    try:
        write(intent, dict(repository=args.repository, digest=args.confirm, request=tag, stable=stable))
    except FileExistsError:
        return attempted
    # An intent is permanent, even after an ambiguous timeout or malformed reply.
    try:
        created = github_create(f"{root}/git/refs", tag)
        require(created["ref"] == tag["ref"] and created["object"]["type"] == "commit"
                and created["object"]["sha"] == commit, "Tag creation not confirmed")
        write(out / "tag-created.json", tag)
        approved(args)
        before_create(True)
        request = dict(tag_name=version, target_commitish=commit, name=version, draft=False,
                       prerelease=not stable, make_latest="false",
                       body=f"Commit `{commit}`\n\nSource archive SHA-256 `{manifest['source_sha256']}`")
        write(out / "release-intent.json", dict(repository=args.repository, digest=args.confirm,
                                                  request=request))
        check_tag(target)
        response = github_create(f"{root}/releases", request)
        check_tag(target)
        url = f"https://github.com/{args.repository}/releases/tag/{version}"
        require(response["html_url"] == url and response["tag_name"] == version
                and response["draft"] is False and response["prerelease"] is request["prerelease"],
                "Release creation not confirmed")
        result = dict(status="release_created" if stable else "prerelease_created", version=version, digest=args.confirm,
                      commit=commit, url=url)
        write(out / "published.json", result)
        return result
    except Pause:
        return dict(status="paused", error="Objection after tag creation. Inspect remote state. Do not retry.")
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        return dict(status="needs_reconciliation", digest=args.confirm,
                    error="Publication started. Inspect the tag and release manually. Do not retry.")


def switch(site, pointer):
    """Replace the local channel in one rename, including the empty channel."""
    with TemporaryDirectory(dir=site) as tmp:
        path = Path(tmp) / "channel"
        write(path, pointer)
        path.replace(site / "current.json")


def read_release(site, pointer):
    version = pointer["version"]
    require(VERSION.fullmatch(version), "Invalid local version")
    folder = site / version
    path = folder / "release.json"
    require(not folder.is_symlink() and digest(path) == pointer["release_sha256"],
            "Local release metadata changed")
    data = json.loads(path.read_bytes())
    require(data["version"] == version and digest(folder / "source.tar") == data["source_sha256"]
            and digest(folder / "health.json") == data["health_sha256"], "Local artifact changed")
    return data


def stage(args, site, manifest, previous):
    version = manifest["target"]["version"]
    destination = site / version
    require(not destination.exists() and not destination.is_symlink(), "Version already staged")
    health = args.health or args.out / "qa/map.json"
    data = dict(version=version, commit=manifest["target"]["commit"], previous=previous,
                candidate_sha256=args.confirm, health_sha256=digest(health),
                source_sha256=manifest["source_sha256"])
    with TemporaryDirectory(dir=site) as tmp:
        folder = Path(tmp) / "staged"
        folder.mkdir(mode=0o700)
        for filename, src, key in (("source.tar", args.out / "source.tar", "source_sha256"),
                                   ("health.json", health, "health_sha256")):
            shutil.copyfile(src, folder / filename)
            require(digest(folder / filename) == data[key], "Changed while staging")
        write(folder / "release.json", data)
        guard(manifest["target"])
        folder.rename(destination)
    return dict(status="staged", release_sha256=digest(destination / "release.json"),
                published=False, **data)


def health_check(folder, target, release):
    result = subprocess.run([sys.executable, "-IB", QA, "--repo", target["repo"],
                             "--commit", target["commit"], "--map", folder / "health.json",
                             "--out", folder / "health", "--artifact", folder / "source.tar"],
                            stdin=subprocess.DEVNULL, capture_output=True)
    report = json.loads(result.stdout)
    require(result.returncode == 0 and report == json.loads((folder / "health/report.json").read_bytes())
            and report["commit"] == target["commit"] and report["status"] == "passed"
            and report["map_sha256"] == release["health_sha256"]
            and report["artifact_sha256"] == release["source_sha256"], "Local health check failed")


def deliver(args, site, current, manifest):
    if args.command == "rollback":
        # Recovery is possible even after the candidate is lost or its review changes.
        require(current and current["release_sha256"] == args.release_sha256, "Not the active release")
        path = site / current["version"] / "release.json"
        require(VERSION.fullmatch(current["version"]) and not path.parent.is_symlink()
                and digest(path) == args.release_sha256, "Current metadata changed")
        previous = json.loads(path.read_bytes())["previous"]
        if previous:
            read_release(site, previous)
        switch(site, previous)
        return dict(status="restored", active=previous, published=False)
    target = manifest["target"]
    guard(target)
    if current:
        read_release(site, current)
    if args.command == "stage":
        return stage(args, site, manifest, current)
    pointer = dict(version=target["version"], release_sha256=args.release_sha256)
    release = read_release(site, pointer)
    require(release["candidate_sha256"] == args.confirm and release["previous"] == current
            and release["source_sha256"] == manifest["source_sha256"], "Stale local promotion")
    folder = site / pointer["version"]
    write(folder / "intent.json", pointer)
    success = False
    try:
        switch(site, pointer)
        health_check(folder, target, release)
        read_release(site, pointer)
        guard(target)
        response = dict(status="promoted", active=pointer, published=False)
        write(folder / "result.json", response)
        success = True
        return response
    except (Pause, OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        response = dict(status="rolled_back", active=current, published=False, error=str(exc))
    finally:
        if not success:
            try:
                if current:
                    read_release(site, current)
                switch(site, current)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                raise Pause(f"Inspect local channel. Automatic rollback unavailable: {exc}") from exc
    write(folder / "result.json", response)
    return response


def local_channel(args):
    site = args.site.resolve()
    require(not args.site.is_symlink(), "Use a dedicated local directory")
    manifest = None
    if args.command != "rollback":
        manifest = approved(args)
        target = manifest["target"]
        require(target["repository"] is None, "Use a local candidate for the isolated channel")
        require(not site.is_relative_to(target["repo"]), "Keep the release channel outside the project")
    if args.command == "stage":
        guard(target)
        if not site.exists():
            site.mkdir(mode=0o700)
            write(site / ".sandcastle", {"format": 1})
            switch(site, None)
    require(site.stat().st_uid == os.getuid() and not site.stat().st_mode & 0o077,
            "Private local directory required")
    marker = site / ".sandcastle"
    channel = site / "current.json"
    require(not marker.is_symlink() and not channel.is_symlink(), "Expected real local files")
    with marker.open() as lock:
        require(json.load(lock) == {"format": 1}, "Invalid release channel")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        current = json.loads(channel.read_bytes())
        require(current is None or (isinstance(current, dict) and
                current.keys() == {"version", "release_sha256"} and VERSION.fullmatch(current["version"])),
                "Invalid channel pointer")
        if current and args.command != "rollback":
            record = site / current["version"] / "result.json"
            require(record.is_file() and json.loads(record.read_bytes()) ==
                    {"status": "promoted", "active": current, "published": False},
                    "Interrupted promotion. Inspect the channel and roll back first")
        return deliver(args, site, current, manifest)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("prepare", allow_abbrev=False)
    for name in ("repo", "map", "review", "out"):
        build.add_argument("--" + name, type=Path, required=True)
    build.add_argument("--version", required=True)
    build.add_argument("--commit", required=True)
    build.add_argument("--repository")
    build.add_argument("--pr", type=int)
    build.add_argument("--retry-from", type=Path)
    build.add_argument("--regression-sha256")
    preview = commands.add_parser("simulate", allow_abbrev=False)
    preview.add_argument("--out", type=Path, required=True)
    preview.add_argument("--confirm", required=True)
    release = commands.add_parser("publish", allow_abbrev=False)
    release.add_argument("--out", type=Path, required=True)
    release.add_argument("--repository", required=True)
    release.add_argument("--confirm", required=True)
    release.add_argument("--stable-version", help="Explicitly publish a stable release of this exact version")
    for name in ("stage", "promote", "rollback"):
        local = commands.add_parser(name, allow_abbrev=False)
        local.add_argument("--site", type=Path, required=True)
        if name != "rollback":
            local.add_argument("--out", type=Path, required=True)
            local.add_argument("--confirm", required=True)
        if name == "stage":
            local.add_argument("--health", type=Path)
        else:
            local.add_argument("--release-sha256", required=True)
    args = parser.parse_args()
    try:
        action = {"prepare": prepare, "simulate": simulate, "publish": publish}.get(args.command, local_channel)
        response = action(args)
    except Pause as exc:
        response = dict(status="paused", error=str(exc))
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        response = dict(status="blocked", error=str(exc))
    print(json.dumps(response, ensure_ascii=False))
    return {"ready_for_review": 0, "simulated": 0, "prerelease_created": 0, "regression": 1,
            "release_created": 0, "staged": 0, "promoted": 0, "restored": 0,
            "rolled_back": 1}.get(response["status"], 2)


if __name__ == "__main__":
    sys.exit(main())
