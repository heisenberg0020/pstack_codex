"""Propose, independently review and replay one bounded Python or Node CLI feature."""
import argparse
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import benny_case as case
import benny_project as project
from benny_reason import SCHEMAS, SHARED, TEXT, choice, record, validate
import benny_watch

SPEC = record(task=TEXT, examples={"type": "array", "items": record(stdin=TEXT, expected_stdout=TEXT)})
PROPOSE = record(decision=choice("propose", "decline"), rationale=TEXT,
                 edits=SCHEMAS["repair"]["properties"]["edits"])
INSTRUCTIONS = {
    "proposal": """Propose one small, general implementation of data.spec.task consistent with
all frozen input/output examples. Replace unique exact substrings only in project.editable.
Never change tests, introduce dependencies, access secrets, call subprocesses or perform extra I/O.
Preserve unrelated behavior. Do not hardcode examples. Decline if ambiguous or out of scope.""",
    "review": """Independently judge the feature against data.spec.task, the original code, diff,
before and after results. Reject hardcoding, unrelated changes, weakened tests, injection, unsafe
I/O, dependencies, unmet requirements or unsupported assumptions. State evidence and residual risk.
Do not propose edits. You are the reviewer, not the implementer.""",
}


def check(job):
    config, spec = job["project"], job["spec"]
    project.check_map(config)
    if config.get("driver", "python") not in ("python", "node"):
        raise ValueError("This feature runner supports Python and Node CLI maps only")
    validate(spec, SPEC)
    examples = spec["examples"]
    if (not spec["task"].strip() or not examples
            or len({item["stdin"] for item in examples}) != len(examples)):
        raise ValueError("Need a task and 1–8 distinct example inputs")
    repo = job["repo"]
    if (project.git(repo, "rev-parse", "HEAD").strip() != job["commit"]
            or project.git(repo, "--no-optional-locks", "status", "--porcelain", "--",
                           *config["editable"], *config["support"])):
        raise ValueError("Checkout or mapped files differ from the selected commit")


def bounded(path, limit=100000):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError("Expected a bounded regular local file")
    return path.read_bytes()


def freeze(path, value, replay):
    if path.is_symlink():
        raise ValueError("Refusing evidence symlinks")
    if path.exists():
        if case.read(path) != value:
            raise ValueError(f"Evidence changed: {path.name}")
    elif replay:
        raise ValueError(f"Missing original evidence: {path.name}")
    else:
        case.save(path, value)


def answer(args, stage, data):
    folder = args.out
    request = folder / f"{stage}.request.json"
    response = folder / f"{stage}.json"
    schema = PROPOSE if stage == "proposal" else SCHEMAS["review"]
    instructions = SHARED.replace("bug investigation", "feature task") + "\n" + INSTRUCTIONS[stage]
    if not request.exists() and response.exists():
        raise ValueError("Response supplied before its request")
    freeze(request, dict(instructions=instructions, schema=schema, data=data), args.replay)
    if not response.exists():
        if args.replay:
            raise ValueError("Missing original worker response")
        if not args.codex:
            raise case.AwaitingAnswer(stage)
        (folder / f"{stage}.started").touch(exist_ok=False)
        benny_watch.worker(request, response)
    result = json.loads(bounded(response))
    validate(result, schema)
    return result


def exercise(job, files):
    config = job["project"]
    driver = config.get("driver", "python")
    suite = project.run(files, config["tests"], "", driver)
    results = [project.run(files, [config["entry"]], item["stdin"], driver)
               for item in job["spec"]["examples"]]
    return dict(suite=case.comparable_suite(suite), examples=results)


def investigate(args, job):
    check(job)
    folder, config, spec = args.out, job["project"], job["spec"]
    files = project.snapshot(job["repo"], job["commit"], config)
    before = exercise(job, files)
    freeze(folder / "before.json", before, args.replay)
    expected = [dict(exit=0, stdout=item["expected_stdout"], stderr="") for item in spec["examples"]]
    if before["suite"]["exit"] or "Ran 0 tests in " in before["suite"]["stderr"]:
        return dict(status="baseline_failed")
    if before["examples"] == expected:
        return dict(status="already_satisfied")
    context = dict(spec=spec, project=config, sources=files, before=before)
    proposal = answer(args, "proposal", context)
    if proposal["decision"] == "decline" or not proposal["rationale"].strip():
        return dict(status="declined")
    updated = project.change(files, proposal["edits"], config["editable"])
    patch = project.make_patch(files, updated, config["editable"])
    after = exercise(job, updated)
    freeze(folder / "after.json", after, args.replay)
    if after["suite"] != before["suite"]:
        return dict(status="regression")
    if after["examples"] != expected:
        return dict(status="acceptance_failed")
    review = answer(args, "review", dict(**context, diff=patch, after=after))
    if (review["decision"] != "approve" or not review["evidence"].strip()
            or not review["risk"].strip()):
        return dict(status="rejected")
    check(job)
    candidate = folder / "candidate.patch"
    if args.replay or candidate.exists():
        if bounded(candidate, 16000) != patch.encode():
            raise ValueError("Reviewed patch differs from the exported candidate")
    else:
        with candidate.open("xb") as f:
            f.write(patch.encode())
    return dict(status="ready_for_review", examples=len(expected), suite_exit=after["suite"]["exit"],
                files=[p for p in config["editable"] if files[p] != updated[p]],
                patch_sha256=sha256(patch.encode()).hexdigest(),
                proof=case.fingerprint([job, before, proposal, patch, after, review]))


def run(args):
    if args.resume or args.replay:
        args.out = (args.resume or args.replay).resolve(strict=True)
    else:
        spec = json.loads(bounded(args.input))
        job = dict(repo=str(args.repo.resolve(strict=True)), commit=args.commit,
                   project=json.loads(bounded(args.map)), spec=spec)
        check(job)
        args.out = args.out.resolve()
        args.out.mkdir(parents=True, mode=0o700)
        case.save(args.out / "task.json", job)
        case.save(args.out / "binding.json", case.fingerprint(job))
    folder = args.out
    report = folder / "report.json"
    with (folder / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        job = json.loads(bounded(folder / "task.json", 1_000_000))
        binding = case.fingerprint(job)
        if binding != case.read(folder / "binding.json"):
            raise ValueError("Frozen inputs changed")
        if args.replay:
            if case.read(report)["status"] != "ready_for_review":
                raise ValueError("Replay requires an approved patch")
        elif report.exists():
            raise ValueError("Case finished. Use --replay on a reviewed candidate")
        try:
            result = investigate(args, job)
        except case.AwaitingAnswer as exc:
            stage = str(exc)
            return dict(status="awaiting_"+stage, case=str(folder),
                        request=str(folder / f"{stage}.request.json"), response=str(folder / f"{stage}.json"))
        result.update(commit=job["commit"], binding=binding)
        freeze(report, result, args.replay)
        output = dict(**result, case=str(folder), report=str(report))
        if result["status"] == "ready_for_review":
            output["patch"] = str(folder / "candidate.patch")
        if args.replay:
            output["status"] = "replay_passed"
        return output


def parse(argv):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path, help="New private output directory")
    mode.add_argument("--continue", dest="resume", type=Path, help="Continue an incomplete case")
    mode.add_argument("--replay", type=Path, help="Rebuild and retest a reviewed patch without workers")
    parser.add_argument("--repo", type=Path)
    parser.add_argument("--commit", help="Full commit at checkout HEAD")
    parser.add_argument("--map", type=Path)
    parser.add_argument("--input", type=Path, help="JSON task and stdin/expected_stdout examples")
    parser.add_argument("--codex", action="store_true", help="Allow isolated Codex CLI calls")
    args = parser.parse_args(argv)
    fields = (args.repo, args.commit, args.map, args.input)
    if (args.out and not all(fields)) or (not args.out and any(fields)) or (args.replay and args.codex):
        parser.error("Use --repo --commit --map --input --out together, --continue DIR or --replay DIR")
    return args


def main(argv=None):
    os.umask(0o077)
    try:
        value = run(parse(argv))
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, AttributeError, RecursionError,
            subprocess.SubprocessError) as exc:
        print(json.dumps(dict(status="blocked", reason=str(exc)), ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(value, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
