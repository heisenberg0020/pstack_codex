"""Review the baseline and verify an exact candidate using trusted local checks."""
import argparse
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
from uuid import uuid4

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import app_trial as desktop
import lead_fork
from lead_pr import _save
import product_review
import project_qa as qa

require = desktop.require
SHA = re.compile("[0-9a-f]{40}")
BAD_INPUT = (OSError, TypeError, ValueError, KeyError, AttributeError, subprocess.SubprocessError, RuntimeError)


def read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=qa.unique_fields)


def digest(obj):
    return sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def revision(repo, ref):
    require(isinstance(ref, str) and (ref == "HEAD" or SHA.fullmatch(ref) or
            re.fullmatch(r"refs/(heads|remotes)/[A-Za-z0-9_./-]+", ref)), "Use HEAD, full ref or commit")
    if ref.startswith("refs/"):
        lead_fork.git(repo, "check-ref-format", ref)
    oid = lead_fork.git(repo, "rev-parse", "--verify", ref + "^{commit}",
                        GIT_NO_REPLACE_OBJECTS="1")[0].decode().strip()
    require(SHA.fullmatch(oid) and (not SHA.fullmatch(ref) or oid == ref), "Expected a commit")
    return oid


def tree_id(repo, commit):
    return lead_fork.git(repo, "rev-parse", "--verify", commit + "^{tree}",
                         GIT_NO_REPLACE_OBJECTS="1")[0].decode().strip()


def validate(plan):
    qa.fields(plan, "product", "checks build timeout_s node_modules desktop candidate_only online")
    checks = plan.get("checks", {})
    require(isinstance(checks, dict) and len(checks) <= 64, "Expected named commands")
    for key in ("candidate_only", "online"):
        values = plan.get(key, [])
        require(isinstance(values, list) and len(set(values)) == len(values), "Expected unique IDs")
    if "desktop" in plan:
        desktop.validate(plan["desktop"])
    ui = [s["check"] for s in plan.get("desktop", {}).get("steps", []) if "check" in s]
    ids = [*checks, *ui, *plan.get("online", [])]
    require(all(desktop.valid_id(s) for s in ids) and len(set(ids)) == len(ids)
            and len(set(s.lower() for s in ids)) == len(ids), "Duplicate or invalid scenario")
    protected = {s for g in plan["product"]["goals"] for s in g.get("preserve", [])}
    require(set(plan.get("candidate_only", [])) <= checks.keys() - protected,
            "An existing path needs both versions")
    build = plan.get("build", [])
    require(isinstance(build, list) and len(build) <= 20 and (not build or checks), "Missing test after build")
    if checks:
        qa.validate(dict(commands=build + list(checks.values()), timeout_s=plan.get("timeout_s", 120),
                         node_modules=plan.get("node_modules", False)))
    return set(ids)


def preview(repo, base, config, memory):
    plan = read(config)
    planned = validate(plan)
    review = product_review.review(repo, revision(repo, base), plan["product"], memory)
    missing = sorted(set(review["requirements"]) - planned)
    if review["status"] == "passed":
        review["status"] = "incomplete" if missing or not planned - set(plan.get("online", [])) else "planned"
    return dict(review, missing=missing)


def environment_id(repo, plan, fixture):
    ui = plan.get("desktop", {})
    if fixture is not None:
        require(ui and fixture.is_dir() and not fixture.is_symlink(), "Use a dedicated desktop fixture")
    evidence = {"fixture": desktop.tree(fixture) if fixture else None}
    if plan.get("node_modules") or ui.get("node_modules"):
        deps = repo / "node_modules"
        require(deps.is_dir() and not deps.is_symlink(), "Expected preinstalled project dependencies")
        evidence["dependencies"] = desktop.tree(deps, links=True)
    if ui and "PSTACK_ELECTRON" in os.environ:
        evidence["electron"] = desktop.digest(Path(os.environ["PSTACK_ELECTRON"]))
    return evidence


def command_checks(repo, plan, pair, folder, env_id):
    states = {name: {} for name in plan["checks"]}
    skip = plan.get("candidate_only", [])
    timeout = plan.get("timeout_s", 120)
    for side, commit in pair.items():
        selected = {k: v for k, v in plan["checks"].items() if side == "candidate" or k not in skip}
        if not selected:
            continue
        with TemporaryDirectory(prefix="verify-") as temp:
            tmp = Path(temp).resolve()
            cwd = qa.snapshot(repo, commit, plan, tmp, {})
            if plan.get("node_modules"):
                for filename in ("package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock"):
                    if (cwd / filename).exists() or (repo / filename).exists():
                        require(desktop.digest(cwd / filename) == desktop.digest(repo / filename),
                                "Dependencies do not match the pinned checkout")
                require(desktop.tree(cwd / "node_modules", links=True) == env_id["dependencies"],
                        "Dependencies changed during preparation")
            env = dict(desktop.environment(tmp, {}, side), CI="1")
            def run(argv, label):
                with qa.process(argv, cwd, env, folder / (side + "-" + label + ".log"), project=True) as child:
                    return child.wait(timeout=timeout)
            for i, argv in enumerate(plan.get("build", [])):
                require(run(argv, f"_build-{i}") == 0, f"{side} build failed")
            for name, argv in selected.items():
                code = run(argv, name)
                states[name][side] = code
    results = {}
    for name, codes in states.items():
        if any(c not in (0, 1) for c in codes.values()):
            result = "unverified"
        elif name in skip:
            result = "candidate_passed" if codes["candidate"] == 0 else "candidate_failed"
        else:
            result = {(0, 0): "preserved", (1, 0): "fixed", (0, 1): "regressed",
                      (1, 1): "unresolved"}[codes["original"], codes["candidate"]]
        results[name] = result
    return results


def exercise(repo, plan, pair, folder, fixture, env_id, requirements):
    checks, statuses = {}, set()
    if plan.get("checks"):
        checks.update(command_checks(repo, plan, pair, folder, env_id))
    summary = {}
    if "desktop" in plan:
        ui = plan["desktop"]
        config = folder / "desktop.json"
        _save(config, ui)
        trial = folder / "pair"
        desktop.prepare(argparse.Namespace(repo=repo, base=pair["original"], candidate=pair["candidate"],
                                          patch=None, fixture=fixture, map=config, out=trial))
        manifest = desktop.load_manifest(trial)
        if fixture:
            require(manifest["fixture"] == env_id["fixture"], "Fixture changed")
        if ui.get("node_modules"):
            require(manifest["sides"]["original"]["dependencies"] == env_id["dependencies"],
                    "Desktop dependencies changed")
        if ui.get("steps") or "explore" in ui:
            report = desktop.check_pair(trial, manifest, folder / "desktop")
            checks.update(report.get("checks", {}))
            statuses.add(report["status"])
            summary["desktop"] = dict(status=report["status"], transition=report["transition"],
                                      counts={k: len(v) for k, v in report.get("findings", {}).items()})
        else:
            statuses.add("prepared")
    pending = plan.get("online", [])
    missing = sorted(set(requirements) - checks.keys() - set(pending))
    if "blocked" in statuses or "unverified" in checks.values():
        status = "blocked"
    elif "failed" in statuses or set(checks.values()) - {"fixed", "preserved", "candidate_passed"}:
        status = "failed"
    elif missing or not checks or "prepared" in statuses:
        status = "incomplete"
    else:
        status = "awaiting_online" if pending else "passed"
    return dict(status=status, checks=checks, missing=missing, online_required=pending, **summary)


def inputs(repo, base, head, config, fixture, memory, fork):
    raw = config.read_bytes()
    plan = json.loads(raw, object_pairs_hook=qa.unique_fields)
    validate(plan)
    b, h = revision(repo, base), revision(repo, head)
    lessons, _ = product_review.applicable_notes(repo, memory, plan["product"]["goals"])
    notes = product_review.decisions(lessons)
    source = dict(repo=str(repo), base=b, head=h, tree=tree_id(repo, h),
                  config=sha256(raw).hexdigest(), notes=digest(notes),
                  environment=environment_id(repo, plan, fixture))
    drivers = ["acceptance.py", "product_review.py", "lead_fork.py", "project_qa.py",
               "app_trial.py", "desktop_qa.cjs"]
    source["implementation"] = digest([desktop.digest(HERE / f) for f in drivers])
    if fork:
        update = read(fork)
        source["fork"] = {key: update["target"][key] for key in ("base", "head")}
        source["fork"]["tree"] = update["merge"].get("tree")
    return source, plan


@contextmanager
def locked(out, repo):
    require(not out.is_symlink() and not out.resolve().is_relative_to(repo), "Use private output outside repo")
    out.mkdir(mode=0o700, exist_ok=True, parents=True)
    require(not out.stat().st_mode & 0o077, "Output must be private")
    fd = os.open(out / "acceptance.lock", os.O_RDWR | os.O_NOFOLLOW | os.O_CREAT, 0o600)
    with os.fdopen(fd, "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def save(out, report):
    _save(out / "report.json", report)
    _save(out / "receipt.json", {"digest": digest(report)})
    return report


def cached(out, source):
    try:
        report = read(out / "report.json")
        require(digest(report) == read(out / "receipt.json")["digest"], "Receipt changed")
        require(report["inputs"] == source and report["status"] != "running", "Inputs changed")
        location = report["evidence"]
        require(re.fullmatch("run-[a-f0-9]{32}", location), "Invalid run")
        folder = out / location
        require(folder.is_dir() and not folder.is_symlink() and
                desktop.tree(folder, links=True) == report["artifacts"], "Artifacts changed")
        return report
    except BAD_INPUT:
        return dict(status="stale", approved=False, reason="missing_or_changed_evidence")


def attest(out, report, event):
    qa.fields(event, "proof results")
    require(report["status"] == "awaiting_online" and event["proof"] == report["proof"],
            "Expected a pending run and matching proof")
    results = event["results"]
    require(isinstance(results, dict) and results.keys() == set(report["online_required"])
            and all(s in ("passed", "failed", "blocked") for s in results.values()),
            "Provide only the declared online checks and outcomes")
    status = "failed" if "failed" in results.values() else "blocked" if "blocked" in results.values() else "passed"
    return save(out, dict(report, status=status, attested=results))


def verify(repo, base, head, config, out, *, reuse=False, online=None, memory=None, fixture=None, fork=None,
           expected=None, previous=None):
    """Never take executable commands, account data or approvals from a fork or an attestation."""
    repo = repo.resolve(strict=True)
    if fixture:
        require(not out.resolve().is_relative_to(fixture.resolve()), "Keep evidence outside fixtures")
    with locked(out, repo):
        def identity():
            return inputs(repo, base, head, config, fixture, memory, fork)

        source, plan = identity()
        if expected and any(source[k] != v for k, v in expected.items()):
            return dict(status="stale", approved=False, reason="changed_plan_or_candidate")
        if previous and previous != source["head"]:
            _, moved = lead_fork.git(repo, "merge-base", "--is-ancestor", previous, source["head"], allowed=(0, 1))
            if moved:
                return dict(status="stale", approved=False, reason="non_fast_forward")
        if reuse or online is not None:
            report = cached(out, source)
            if identity()[0] != source:
                return dict(status="stale", approved=False, reason="changed_during_inspection")
            return attest(out, report, online) if online is not None else report

        b, h = source["base"], source["head"]
        folder = out / ("run-" + uuid4().hex)
        folder.mkdir(mode=0o700)
        result = dict(status="running", inputs=source, base=b, head=h, approved=False, evidence=folder.name)
        save(out, result)
        review = product_review.review(repo, b, plan["product"], memory)
        _save(folder / "product.json", review)
        comparison = lead_fork.local_comparison(repo, b, h)
        _save(folder / "comparison.json", comparison)
        merge = comparison["merge"]
        result["requirements"] = review["requirements"]
        result["findings"] = sorted({f["kind"] for f in review["findings"]})
        result["conflicts"] = merge["conflicts"]
        if merge["conflicts"]:
            result["status"] = "conflict"
        elif merge["behind"] or merge.get("tree") != source["tree"]:
            result["status"] = "sync_required"
        elif fork and any(value != source[k] for k, value in source["fork"].items()):
            result["status"] = "fork_moved"
        elif review["status"] != "passed":
            result["status"] = "review_required"
        else:
            pair = dict(original=b, candidate=h)
            result.update(exercise(repo, plan, pair, folder, fixture, source["environment"], review["requirements"]))
        result["artifacts"] = desktop.tree(folder, links=True)
        result["proof"] = digest(result)
        if identity()[0] != source:
            return save(out, dict(result, status="stale", reason="changed_during_execution"))
        return save(out, result)


def watch(repo, base, head, config, out, *, cycles, interval, wait=time.sleep, **options):
    """Follow a trusted local branch. Never run an upstream-only revision or edited test plan."""
    require(head.startswith("refs/heads/") and 1 <= cycles <= 1440 and 30 <= interval <= 3600,
            "Specify a local branch, 1–1440 cycles, and 30–3600 seconds")
    expected = {"config": desktop.digest(config)}
    previous = revision(repo, head)
    for tick in range(cycles):
        if tick:
            wait(interval)
        if (out / "STOP").exists():
            yield dict(status="paused", approved=False)
            return
        def check(reuse):
            return verify(repo, base, head, config, out, expected=expected, previous=previous, reuse=reuse, **options)
        report = check(True)
        if report.get("reason") == "missing_or_changed_evidence":
            report = check(False)
        yield report
        if report.get("reason") in {"changed_plan_or_candidate", "non_fast_forward"}:
            return
        previous = report.get("head", previous)


def display(report):
    print(json.dumps({k: v for k, v in report.items() if k != "inputs"}, ensure_ascii=False), flush=True)


def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("action", choices=("plan", "run", "status", "attest", "watch"))
    for opt in ("repo", "map"):
        parser.add_argument("--" + opt, type=Path, required=True)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--memory", type=Path)
    parser.add_argument("--fixture", type=Path)
    parser.add_argument("--fork-report", type=Path)
    parser.add_argument("--online", type=Path)
    parser.add_argument("--merged", help="Check the landed file tree against this exact proof")
    parser.add_argument("--cycles", type=int)
    parser.add_argument("--interval", type=int, default=60)
    args = parser.parse_args(argv)
    if (args.online is not None) != (args.action == "attest") or (args.merged and args.action != "status"):
        parser.error("Use --online only with attest, --merged only with status")
    if args.action == "plan":
        report = preview(args.repo, args.base, args.map, args.memory)
        display(report)
        return 0 if report["status"] == "planned" else 2
    if not args.out:
        parser.error("Specify a private --out directory")
    paths = (args.repo, args.base, args.head, args.map, args.out)
    options = dict(fixture=args.fixture, memory=args.memory, fork=args.fork_report)
    if args.action == "watch":
        if not args.cycles:
            parser.error("Set a bounded --cycles for watch")
        for report in watch(*paths, **options, cycles=args.cycles, interval=args.interval):
            display(report)
        return 0 if report["status"] == "passed" else 2
    report = verify(*paths, **options, reuse=args.action == "status",
                    online=read(args.online) if args.online else None)
    if args.merged and report["status"] == "passed":
        commit = revision(args.repo, args.merged)
        report["merged_tree_matches"] = tree_id(args.repo, commit) == report["inputs"]["tree"]
        if not report["merged_tree_matches"]:
            report["status"] = "stale"
    display(report)
    return 0 if report["status"] == "passed" else 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BAD_INPUT as error:
        print(json.dumps({"status": "blocked", "error": type(error).__name__, "reason": str(error)[:240]}),
              file=sys.stderr)
        sys.exit(2)
