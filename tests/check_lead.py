"""Run the durable QA and release hold exercise without network, workers or publishing."""
import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def invoke(out, expected):
    cmd = [sys.executable, "-IB", ROOT / "tools/engineering_lead.py", "--plan", out / "plan.json",
           "--out", out / "queue"]
    result = subprocess.run(cmd, text=True, capture_output=True, timeout=90)
    if result.returncode != expected:
        raise RuntimeError(f"Unexpected lead result {result.stdout} {result.stderr}")
    return json.loads(result.stdout)["tasks"]


def verify(repo, commit, out):
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    plan = json.loads((repo / "examples/project-qa/sqlite.json").read_bytes())
    # No browser installation or package download on hosted runners.
    del plan["browser"]
    plan["sqlite"]["rows"] = [["api"]]
    (out / "checks.json").write_text(json.dumps(plan))
    common = dict(repo=str(repo), head=commit, map="checks.json")
    version = "v0.0.913"
    jobs = [dict(id="server", kind="qa", **common),
            dict(id="package", kind="candidate", depends_on=["server"], version=version,
                 review="review.json", **common)]
    (out / "plan.json").write_text(json.dumps(dict(tasks=jobs)))
    results = []
    for objections, code, status in [(["pending review"], 2, "paused"), ([], 0, "ready_for_review"),
                                     (["late objection"], 2, "paused"), ([], 0, "ready_for_review")]:
        review = dict(commit=commit, version=version, objections=objections)
        (out / "review.json").write_text(json.dumps(review))
        state = invoke(out, code)
        if state != dict(server="passed", package=status):
            raise RuntimeError(f"Unexpected state: {state}")
        results.append(state)
    events = (out / "queue/events.jsonl").read_text().splitlines()
    counts = Counter(e["task"] for e in map(json.loads, events) if e["phase"] == "started")
    if counts != {"server": 1, "package": 2}:
        raise RuntimeError("Lost a dependency or repeated a finished job")
    packet = json.loads((out / "queue/summary.json").read_bytes())["package"]
    summary = dict(commit=commit, stages=results, started=counts, candidate=packet["digest"], published=False)
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--commit", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repo", type=Path, default=ROOT)
    args = parser.parse_args()
    verify(args.repo.resolve(), args.commit, args.out.resolve())
