"""Replay a trusted parent/child repair entirely in temporary Git archives."""
import argparse
from hashlib import sha1, sha256
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory, TemporaryFile

ROOT = Path(__file__).resolve().parents[1]
SHA = re.compile("[0-9a-f]{40}")
DIFF = ("--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", "--ignore-submodules=none")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def unique(pairs):
    value = dict(pairs)
    require(len(value) == len(pairs), "Duplicate map keys")
    return value


def validate(mapping):
    require(isinstance(mapping, dict) and set(mapping) == {
        "editable", "control", "regression", "expected_failure"}, "Unexpected replay map")
    paths = mapping["editable"]
    require(isinstance(paths, list) and paths and all(isinstance(p, str) for p in paths)
            and len(set(paths)) == len(paths), "Expected unique editable files")
    for name in ("control", "regression"):
        command = mapping[name]
        require(isinstance(command, list) and len(command) >= 2
                and all(isinstance(arg, str) and "\0" not in arg for arg in command)
                and command[0] in {"node", "python3"} and command[1] not in paths,
                "Use a read-only node or python3 test script")
    scripts = [mapping[name][1] for name in ("control", "regression")]
    require(all(re.fullmatch(r"[\w][\w.-]*(/[\w][\w.-]*)*", p) for p in paths + scripts)
            and mapping["control"] != mapping["regression"], "Expected distinct checks and relative paths")
    message = mapping["expected_failure"]
    require(isinstance(message, str) and message.strip() and len(message.splitlines()) == 1,
            "Expected a single diagnostic line")


def git(root, *args, data=None, output=subprocess.PIPE):
    env = dict(PATH=os.environ["PATH"], GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1",
               GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_OPTIONAL_LOCKS="0")
    result = subprocess.run(["git", "--no-pager", *args], cwd=root, env=env,
                            input=data if data is not None else b"", stdout=output,
                            stderr=subprocess.PIPE, timeout=60, check=True)
    return result.stdout


def tree(repo, commit):
    listing = git(repo, "ls-tree", "-rz", commit)
    files = {}
    for item in listing.rstrip(b"\0").split(b"\0"):
        head, path = item.split(b"\t", 1)
        mode, kind, blob = head.split()
        require(kind == b"blob" and mode in {b"100644", b"100755"}, "Expected regular Git files")
        files[path.decode()] = (mode == b"100755", blob.decode())
    return files


def manifest(root):
    result = {}
    for path in root.rglob("*"):
        require(not path.is_symlink(), "Unexpected symlink")
        if path.is_dir():
            continue
        require(path.is_file(), "Unexpected special file")
        data = path.read_bytes()
        blob = sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()
        result[path.relative_to(root).as_posix()] = (bool(path.stat().st_mode & 0o111), blob)
    return result


def extract(repo, sha, dest, expected):
    with TemporaryFile() as archive:
        git(repo, "archive", "--format=tar", sha, output=archive)
        archive.seek(0)
        with tarfile.open(fileobj=archive) as tar:
            require(all(m.isfile() or m.isdir() for m in tar), "Archive contains links or special files")
            tar.extractall(dest, filter="data")
    require(manifest(dest) == expected, "Archived files or modes differ from the Git tree")


def observe(command, root, scratch):
    executable = shutil.which(command[0])
    require(executable, "Missing test runtime")
    exe = Path(executable).resolve()
    flags = ["-ESB"] if command[0] == "python3" else ["--"]
    with TemporaryDirectory(dir=scratch) as home, TemporaryFile() as out, TemporaryFile() as err:
        env = dict(HOME=home, TMPDIR=home, PATH=os.pathsep.join([str(exe.parent), os.defpath]),
                   LC_ALL="C", TZ="UTC")
        with subprocess.Popen([str(exe), *flags, *command[1:]], cwd=root, env=env,
                              stdin=subprocess.DEVNULL, stdout=out, stderr=err, start_new_session=True) as proc:
            try:
                status = proc.wait(timeout=30)
            finally:
                proc.poll()
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        result = {"exit": status}
        for name, handle in (("stdout", out), ("stderr", err)):
            handle.seek(0)
            raw = handle.read(262145)
            require(len(raw) <= 262144, "Excessive check output")
            result[name] = raw.decode()
        return result


def check(stage, root, expected, scratch, report):
    mapping = report["map"]
    checks = report["checks"][stage] = {}
    for key in ("control", "regression"):
        observed = checks[key] = observe(mapping[key], root, scratch)
        require(manifest(root) == expected, "Test changed the archived tree")
        lines = observed["stdout"].splitlines() + observed["stderr"].splitlines()
        marker = mapping["expected_failure"] in lines
        if stage == "before" and key == "regression":
            require(observed["exit"] == 1 and marker, "Expected original failure did not reproduce")
        else:
            require(observed["exit"] == 0 and not marker, f"{stage} {key} failed")


def replay(args, report):
    before, after, repo = args.before, args.after, args.repo
    require(SHA.fullmatch(before) and SHA.fullmatch(after), "Use full lowercase commit IDs")
    require(args.map.is_file() and not args.map.is_symlink() and args.map.stat().st_size <= 65536,
            "Expected a trusted local map")
    raw = args.map.read_bytes()
    mapping = json.loads(raw, object_pairs_hook=unique)
    validate(mapping)
    report.update(map=mapping, map_sha256=sha256(raw).hexdigest())
    require(Path(os.fsdecode(git(repo, "rev-parse", "--show-toplevel").strip())).resolve() == repo,
            "Use the checkout root")
    for commit in (before, after):
        require(git(repo, "rev-parse", "--verify", commit + "^{commit}").decode().strip() == commit,
                "Not an exact commit")
    headers = git(repo, "cat-file", "commit", after).split(b"\n\n", 1)[0].splitlines()
    require([line for line in headers if line.startswith(b"parent ")] == [b"parent " + before.encode()],
            "The fix must have the failing commit as its sole direct parent")
    old, new = tree(repo, before), tree(repo, after)
    require(old.keys() == new.keys() and all(old[p][0] == new[p][0] for p in old),
            "Added, removed, renamed or mode-changed files")
    require(set(mapping["editable"]) | {mapping[k][1] for k in ("control", "regression")} <= old.keys(),
            "Mapped file missing")
    changes = git(repo, "diff", *DIFF, "--name-only", "-z", before, after, "--").decode().split("\0")[:-1]
    report["files"] = changes
    require(changes and set(changes) == {p for p in old if old[p] != new[p]}
            and set(changes) <= set(mapping["editable"]), "Empty or out-of-scope patch")
    patch = git(repo, "diff", *DIFF, "--binary", "--full-index", "--src-prefix=a/", "--dst-prefix=b/",
                before, after, "--")
    report.update(patch_sha256=sha256(patch).hexdigest(),
                  before_tree=git(repo, "rev-parse", before + "^{tree}").decode().strip(),
                  after_tree=git(repo, "rev-parse", after + "^{tree}").decode().strip())
    with TemporaryDirectory(dir=args.out, prefix="replay-") as tmp:
        scratch = Path(tmp)
        source, reference = scratch / "before", scratch / "after"
        extract(repo, before, source, old)
        extract(repo, after, reference, new)
        check("before", source, old, scratch, report)
        git(source, "apply", "--no-index", "--whitespace=nowarn", "-", data=patch)
        require(manifest(source) == new, "Patched files or modes differ from the fix")
        report["patched_tree_matches_after"] = True
        check("patched", source, new, scratch, report)
        check("after", reference, new, scratch, report)
        report["status"] = "passed"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--before", required=True)
    parser.add_argument("--after", required=True)
    parser.add_argument("--map", type=Path, required=True)
    parser.add_argument("--repo", type=Path, default=ROOT)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    os.umask(0o077)
    report = dict(status="failed", before=args.before, after=args.after, checks={})
    try:
        args.repo = args.repo.resolve(strict=True)
        args.out = args.out.resolve()
        require(not args.out.is_relative_to(args.repo) and not args.out.is_relative_to(ROOT),
                "Use a new output directory outside the checkout")
        args.out.mkdir(mode=0o700, parents=True)
        try:
            replay(args, report)
        except (OSError, ValueError, TypeError, RecursionError, tarfile.TarError, subprocess.SubprocessError) as exc:
            report["reason"] = str(exc)
        with (args.out / "report.json").open("x", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
            f.write("\n")
    except (OSError, ValueError) as exc:
        print(json.dumps(dict(status="blocked", reason=str(exc))), file=sys.stderr)
        return 1
    print(json.dumps(dict(status=report["status"], report=str(args.out / "report.json"))))
    return int(report["status"] != "passed")


if __name__ == "__main__":
    raise SystemExit(main())
