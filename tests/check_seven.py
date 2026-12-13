"""CI exercise of the real lead service, two local queues and shared QA history."""
import argparse
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
SERVICE = ROOT / "tools/lead_service.py"
PROBE = {"commands": [["{python}", "-IB", "totals.py"]],
         "sqlite": {"query": "SELECT value FROM totals", "rows": [[15]]}}
APP = """import os, sqlite3
items = [12, 3]
with sqlite3.connect(os.environ['QA_DB']) as db:
    db.execute('CREATE TABLE totals(value INTEGER)')
    db.execute('INSERT INTO totals VALUES (?)', (items[0],))
"""


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def read(path):
    return json.loads(path.read_bytes())


def exercise(tmp):
    app = tmp / "app"
    app.mkdir()
    env = dict(PATH=os.environ["PATH"], HOME=str(tmp), TMPDIR=str(tmp), GIT_CONFIG_NOSYSTEM="1",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0",
               GIT_AUTHOR_NAME="Fixture", GIT_COMMITTER_NAME="Fixture",
               GIT_AUTHOR_EMAIL="fixture@example.org", GIT_COMMITTER_EMAIL="fixture@example.org")

    def run(*command):
        return subprocess.run(command, env=env, cwd=tmp, timeout=60, check=True,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True).stdout.strip()

    def git(*args):
        return run("git", "-C", app, *args)

    def revision(source):
        (app / "totals.py").write_text(source)
        git("add", "totals.py")
        git("commit", "-qm", "Local QA fixture")
        return git("rev-parse", "HEAD")

    def cli(*args):
        return json.loads(run(sys.executable, "-IB", SERVICE, *args))

    def enqueue(plan, head, *tasks):
        packet = tmp / "incoming.json"
        incoming = [dict(kind="qa", id=name, repo="app", map="checks.json", head=head, depends_on=deps)
                    for name, deps in tasks]
        packet.write_text(json.dumps(dict(tasks=incoming)))
        command = ["enqueue", "--plan", plan, "--input", packet]
        require(cli(*command)["added"] == len(tasks), "Append failed")
        require(cli(*command)["added"] == 0, "Duplicate append was not idempotent")

    until = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()

    def service(plan, state, max_polls):
        return cli("run", "--plan", plan, "--repo", app, "--out", state, "--until", until,
                   "--memory", tmp / "history.sqlite", "--polls", "1", "--max-polls", str(max_polls),
                   "--max-tasks", "2")

    def check_run(folder, head, expected):
        record = read(folder / "report.json")
        require(record["commit"] == head and record["map_sha256"] == map_hash, "Lost revision or QA scope")
        require(record["status"] == expected and len(record["checks"]) == 2, "Missing QA evidence")
        command, query = record["checks"]
        require(command["kind"] == "command" and command["status"] == "passed"
                and query["kind"] == "sqlite" and query["status"] == expected, "Wrong QA outcome")
        rows = [[15]] if expected == "passed" else [[12]]
        require(query["rows"] == rows, "Unexpected data in isolated SQLite database")

    git("init", "-q")
    checks = tmp / "checks.json"
    checks.write_text(json.dumps(PROBE))
    map_hash = sha256(checks.read_bytes()).hexdigest()
    old = revision(APP)
    plan, state = tmp / "first.json", tmp / "first"
    plan.write_text('{"tasks":[]}')
    idle = service(plan, state, 2)
    require(idle["status"] == "yielded" and idle["polls"] == 1 and idle["dispatches"] == 0, "Idle start failed")
    enqueue(plan, old, ("original", []))
    failed = service(plan, state, 2)
    require(failed["status"] == "poll_budget_exhausted" and failed["tasks"] == {"original": "failed"}
            and failed["dispatches"] == 1 and failed["polls"] == 2, "Lost first queue's poll budget")
    require(service(plan, state, 2) == failed, "Restart reset poll budget")
    prior = read(state / "queue/summary.json")["original"]
    check_run(state / "queue/original" / prior["evidence"], old, "failed")

    new = revision(APP.replace("items[0]", "sum(items)"))
    require(old != new and git("rev-parse", "HEAD^") == old, "Expected a direct fix")
    plan, state = tmp / "next.json", tmp / "next"
    enqueue(plan, new, ("fixed", []))
    green = service(plan, state, 6)
    require(green["status"] == "yielded" and green["tasks"] == {"fixed": "passed"}
            and green["dispatches"] == 1, "Corrected task did not run")
    queue = state / "queue"
    lessons = read(queue / "fixed/lessons.json")
    require(lessons["repeat_qa"] and len(lessons["recent"]) == 1 and
            lessons["recent"][0]["revision"] == old and lessons["recent"][0]["status"] == "failed",
            "New queue did not recall the failing revision")
    result = read(queue / "summary.json")["fixed"]
    require(result["repeated_after_failure"] and result["first_evidence"] != result["evidence"],
            "Expected two distinct QA archives")
    for key in ("first_evidence", "evidence"):
        check_run(queue / "fixed" / result[key], new, "passed")

    enqueue(plan, new, ("followup", ["fixed"]), ("over_budget", ["followup"]))
    stop = state / "STOP"
    stop.touch()
    paused = service(plan, state, 6)
    require(paused == {**green, "status": "paused"}, "STOP consumed a poll or dispatched work")
    stop.unlink()
    done = service(plan, state, 6)
    require(done["status"] == "task_budget_exhausted" and done["dispatches"] == done["polls"] == 2
            and done["tasks"] == {"fixed": "passed", "followup": "passed", "over_budget": "deferred"},
            "Lost service budget or completed dependency")
    require(service(plan, state, 6) == done and not (queue / "over_budget").exists(),
            "Restart dispatched beyond the task limit")
    require(not read(queue / "followup/lessons.json")["repeat_qa"], "Green result did not clear repeat flag")
    verify = read(queue / "summary.json")["followup"]
    check_run(queue / "followup" / verify["evidence"], new, "passed")
    require(len(list((queue / "fixed").glob("run-*"))) == 2 and
            len(list((queue / "followup").glob("run-*"))) == 1, "Unexpected QA redispatch")
    require(not git("status", "--porcelain"), "QA modified checkout")
    return dict(stages=[s["status"] for s in (idle, failed, green, paused, done)],
                polls=[failed["polls"], done["polls"]], dispatches=[failed["dispatches"], done["dispatches"]],
                tasks=done["tasks"], duplicate_enqueues_ignored=True, restart_limits_preserved=True,
                memory=dict(queues=2, recalled="failed", corrected_qa_passes=2, followup_qa_passes=1))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    head = subprocess.check_output(["git", "-C", ROOT, "rev-parse", "HEAD"], text=True, timeout=10).strip()
    require(head == args.commit, "Verification commit differs from checkout")
    args.out.mkdir(parents=True, exist_ok=False, mode=0o700)
    with TemporaryDirectory(prefix="poteto-service-") as tmp:
        report = dict(commit=head, status="passed", **exercise(Path(tmp).resolve()))
    (args.out / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
