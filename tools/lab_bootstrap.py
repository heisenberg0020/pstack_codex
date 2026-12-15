"""Discover a trusted local HTTP application and exercise it in a temporary environment."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from arena import write
from arena_workspace import snapshot
from benny_project import git
from engineering_lab import patched, spec_from
import engineering_lab_env as env
from engineering_lab_env import require
from lab_server import browse, discover, prepare
import project_qa as qa


def checkout(repo, commit):
    names = sorted(p for p in env.tracked(repo, commit) if env.safe(p))
    require(0 < len(names) <= 512, "Expected a small text project")
    files = snapshot(repo, commit, {"editable": names, "support": []})
    env.check_disclosure(files)
    return files


def observation(browser, expected):
    pages = {v["path"]: v["visible_text"] for v in browser["visits"] if "button" not in v}
    matches = []
    for v in browser["visits"]:
        if "button" not in v or v["path"] not in pages:
            continue
        before, after = pages[v["path"]], v["visible_text"]
        if (before != after if not expected else expected not in before and expected in after):
            matches.append(dict(path=v["path"], button=v["button"]["text"]))
    return matches


def exercise(project, files, packages, out, expected, receipt):
    out.mkdir(mode=0o700)
    browser = dict(path="/", explore=dict(limit=8, depth=2, buttons=True, capture_text=True))
    result = browse(project, files, packages, out, browser, receipt)
    receipt["matches"] = observation(result, expected)
    receipt["passed"] = bool(receipt["matches"])


def run(args, report):
    repo = args.repo.resolve(strict=True)
    commit = git(repo, "rev-parse", "HEAD").strip()
    report["commit"] = commit
    require(not git(repo, "--no-optional-locks", "status", "--porcelain", "--untracked-files=no"),
            "Commit tracked changes first")
    original = checkout(repo, commit)
    report["project"] = project = discover(original)
    report["runtime"] = env.runtime(project)
    report["expected"] = args.expect
    packages = spec_from(args.input).get("packages", []) if args.input else []
    current, app = original, project
    if args.lab:
        require(args.input, "A lab proposal requires its original --input")
        current, report["patch_sha256"] = patched(repo, args.input, args.lab, original, commit)
        app = discover(current)
        require(app["entry"] == project["entry"], "Server entry changed")
        report["before"] = {}
        exercise(project, original, packages, args.out / "before", args.expect, report["before"])
    report["after"] = {}
    exercise(app, current, packages, args.out / "after", args.expect, report["after"])
    require(git(repo, "rev-parse", "HEAD").strip() == commit, "Checkout moved")
    if not report["after"]["passed"]:
        raise qa.Failed("No explored button revealed the expected new visible text")
    if args.lab:
        report["transition"] = "green_to_green" if report["before"]["passed"] else "red_to_green"
    report["status"] = "passed"


def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--expect", default="")
    parser.add_argument("--lab", type=Path)
    parser.add_argument("--input", type=Path)
    args = parser.parse_args(argv)
    args.out = args.out.resolve()
    if args.out.is_relative_to(args.repo.resolve()) or args.out.exists():
        parser.error("Use a new evidence directory outside the project")
    args.out.mkdir(parents=True, mode=0o700)
    report = {}
    try:
        run(args, report)
    except qa.Failed as exc:
        report.update(status="failed", error=str(exc))
    except (RuntimeError, SyntaxError, ValueError, OSError, TypeError, KeyError, subprocess.SubprocessError,
            tarfile.TarError, zipfile.BadZipFile) as exc:
        report.update(status="blocked", error=str(exc))
    write(args.out / "report.json", report)
    print(json.dumps(report, ensure_ascii=False))
    return {"passed": 0, "failed": 1, "blocked": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
