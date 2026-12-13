"""Replay the feedback CLI and save a self-contained evidence directory."""
import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path


CLI = Path("experiments/prototype-feedback")
CSV = Path("experiments/attempts.csv")
NORMAL = b"job,attempt,status\nA,1,ok\nB,2,ok\nC,1,failed\nD,1,ok\nE,3,ok\nF,1,ok\nG,2,failed\n"
REVIEW = NORMAL.replace(b"E,3,ok", b"E,3,needs_review")
ERROR = b"E, attempt 3: conflicting statuses ['failed', 'ok']\n"


def verify(root, out):
    report = {"ok": False, "python": sys.version.split()[0], "cases": {}}
    sources = {name: root / name for name in (CSV, CLI / "v1.py", CLI / "v2.py")}
    sources[Path("tools/verify.py")] = Path(__file__)
    try:
        for name, source in sources.items():
            (out / name).parent.mkdir(parents=True, exist_ok=True)
            (out / name).write_bytes(source.read_bytes())

        original = (out / CSV).read_bytes()
        conflict = original + b"E,3,failed\n"
        header, *rows = (conflict + b"E,3,failed\n").splitlines(keepends=True)
        cases = (
            ("v1", "normal", original, 0, NORMAL, b""),
            ("v2", "normal", original, 0, NORMAL, b""),
            ("v1", "conflict", conflict, 1, b"", ERROR),
            ("v2", "conflict", conflict, 0, REVIEW, b""),
            ("v2", "reordered", header + b"".join(reversed(rows)), 0, REVIEW, b""),
            ("v2", "newer", conflict + b"E,10,ok\n", 0, NORMAL.replace(b"E,3,", b"E,10,"), b""),
        )
        for version, case, data, code, expected, error in cases:
            key = f"{version}-{case}"
            (out / f"{key}.stdin").write_bytes(data)
            cmd = [sys.executable, "-I", "-B", str(CLI / f"{version}.py")]
            stdout, stderr = out / f"{key}.stdout", out / f"{key}.stderr"
            with stdout.open("wb") as output, stderr.open("wb") as errors:
                try:
                    result = subprocess.run(cmd, cwd=root, input=data, stdout=output, stderr=errors, timeout=10)
                except subprocess.TimeoutExpired:
                    report["cases"][key] = {"ok": False, "failed": ["timeout"], "exit": None}
                    raise
            checks = {
                "exit": result.returncode == code,
                "stdout": stdout.read_bytes() == expected,
                "stderr": stderr.read_bytes() == error,
            }
            report["cases"][key] = {
                "exit": result.returncode,
                "ok": all(checks.values()),
                "failed": [k for k, passed in checks.items() if not passed],
            }

        if any(source.read_bytes() != (out / name).read_bytes() for name, source in sources.items()):
            raise ValueError("Source changed during verification")
        report["ok"] = all(item["ok"] for item in report["cases"].values())
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        report["error"] = str(exc)
    report["sha256"] = {
        path.relative_to(out).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(out.rglob("*")) if path.is_file()
    }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--out", type=Path, required=True, help="New directory, must not exist")
    args = parser.parse_args()
    try:
        args.out.mkdir(parents=True)
    except OSError as exc:
        parser.error(str(exc))
    report = verify(args.root, args.out)
    target = args.out / "report.json"
    target.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("PASS" if report["ok"] else "FAIL", target)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
