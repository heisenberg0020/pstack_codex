"""End-to-end acceptance outside unittest discovery (prepare runs those tests)."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]


def drive(repo, command, commit, dest, source=None, *, reject=False):
    args = [sys.executable, "-IB", "tools/relay.py", command,
            "--commit", commit, "--out", dest]
    if source:
        args.extend(["--from-dir", source])
    run = subprocess.run(args, cwd=repo, capture_output=True, text=True, timeout=240)
    if reject:
        if not run.returncode or (dest / "candidate").exists():
            raise RuntimeError(f"Invalid handoff accepted: {dest}")
        print("REJECTED", dest.name, run.stderr.strip().splitlines()[-1])
    elif run.returncode:
        raise RuntimeError(run.stdout + run.stderr)
    else:
        print(run.stdout.strip().splitlines()[-1])


def main():
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        incoming = work / "incoming"
        drive(ROOT, "prepare", commit, incoming)
        other = work / "independent"
        subprocess.run(["git", "clone", "-q", "--no-local", str(ROOT), other], check=True)
        old = time.time() - 12 * 3600
        for path in incoming.rglob("*"):
            os.utime(path, (old, old))
        drive(other, "review", commit, work / "review", incoming)
        artifact = work / "review/candidate"
        archive = next(artifact.glob("*.tar.gz"))
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        if (artifact / "SHA256SUMS").read_text() != f"{digest}  {archive.name}\n":
            raise RuntimeError("Candidate digest is incorrect")

        manifest = incoming / "handoff.json"
        record = json.loads(manifest.read_bytes())
        manifest.unlink()
        drive(other, "review", commit, work / "interrupted", incoming, reject=True)
        manifest.write_text(json.dumps({**record, "commit": "0" * 40}))
        drive(other, "review", commit, work / "wrong-sha", incoming, reject=True)
        manifest.write_text(json.dumps(record))
        case = "proof/v2-conflict.stdout"
        (incoming / case).write_bytes(b"broken")
        drive(other, "review", commit, work / "tampered", incoming, reject=True)
        record["files"][case] = hashlib.sha256(b"broken").hexdigest()
        manifest.write_text(json.dumps(record))
        drive(other, "review", commit, work / "forged-manifest", incoming, reject=True)
        shutil.copyfile(ROOT / "experiments/prototype-feedback/v1.py",
                        other / "experiments/prototype-feedback/v2.py")
        drive(other, "review", commit, work / "dirty", incoming, reject=True)


if __name__ == "__main__":
    main()
