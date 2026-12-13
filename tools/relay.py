"""Hand off one immutable commit between independent verification jobs."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
PYTHON = sys.version.split()[0]


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, timeout=60).decode().strip()


def run(root, *args):
    subprocess.run([sys.executable, "-I", "-B", *args], cwd=root, check=True, timeout=210)


def checks(root, out):
    run(root, "tools/doctor.py", "--source-only")
    run(root, "experiments/prototype-feedback/test_replay.py")
    run(root, "tools/verify.py", "--out", out / "proof")
    run(root, "tools/benny.py", "--input", "examples/feedback/conflict.json",
        "--out", out / "feedback")
    receipts = list((out / "feedback").glob("receipt-*.json"))
    if len(receipts) != 1 or json.loads(receipts[0].read_bytes())["status"] != "verified_existing_fix":
        raise ValueError("Benny did not verify the existing fix")


def inventory(directory):
    if any(path.is_symlink() for path in directory.rglob("*")):
        raise ValueError("Unexpected symlink in the handoff")
    return {p.relative_to(directory).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(directory.rglob("*")) if p.is_file() and p != directory / "handoff.json"}


def assert_head(sha):
    if git("rev-parse", "HEAD") != sha or git("status", "--porcelain", "--untracked-files=no"):
        raise ValueError("Expected an unchanged checkout of the specified commit")
    if git("ls-files", "--others", "--exclude-standard", "--", "tools", "tests", "experiments", "examples"):
        raise ValueError("Unexpected untracked files in the application or tests")


def prepare(sha, out):
    checks(ROOT, out)
    run(ROOT, "-m", "unittest", "discover", "-s", "tests")
    assert_head(sha)
    manifest = {"commit": sha, "python": PYTHON, "files": inventory(out)}
    (out / "handoff.json").write_text(json.dumps(manifest, indent=2) + "\n")


def review(sha, incoming, out):
    files = inventory(incoming)
    manifest = json.loads((incoming / "handoff.json").read_bytes())
    if not isinstance(manifest, dict) or manifest.get("python") != PYTHON:
        raise ValueError(f"Use the Python patch version recorded in handoff.json (current {PYTHON})")
    if manifest != {"commit": sha, "python": PYTHON, "files": files}:
        raise ValueError("Handoff is incomplete, changed, or for another commit")
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        archive = work / f"poteto-{sha[:12]}.tar.gz"
        git("archive", "--format=tar.gz", "--output", str(archive), sha)
        with tarfile.open(archive) as tar:
            tar.extractall(work / "source", filter="data")
        checks(work / "source", out)
        if inventory(out) != files:
            raise ValueError("The release replay differs from the first job")
        assert_head(sha)
        ready = out / "candidate"
        ready.mkdir()
        data = archive.read_bytes()
        (ready / archive.name).write_bytes(data)
        (ready / "SHA256SUMS").write_text(f"{hashlib.sha256(data).hexdigest()}  {archive.name}\n")
        (ready / "review.json").write_text(json.dumps({
            "commit": sha, "state": "ready_for_review",
            "proof_sha256": manifest["files"]["proof/report.json"],
        }, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["prepare", "review"])
    parser.add_argument("--commit", required=True, help="Exact commit SHA, not a movable ref")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--from-dir", type=Path)
    args = parser.parse_args()
    if sys.version_info < (3, 12):
        parser.error("Use Python 3.12 or newer for safe archive extraction")
    if (args.stage == "review") != bool(args.from_dir):
        parser.error("Only review requires --from-dir")
    assert_head(args.commit)
    out = args.out.resolve()
    out.mkdir(parents=True)
    if args.stage == "prepare":
        prepare(args.commit, out)
    else:
        review(args.commit, args.from_dir.resolve(), out)
    print(f"PASS {args.stage} {args.commit} {out}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, tarfile.TarError, subprocess.SubprocessError) as exc:
        sys.exit(f"FAIL {exc}")
