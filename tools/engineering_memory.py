"""Project-local, data-only engineering outcomes. Never import instructions or model text."""
from contextlib import contextmanager
from hashlib import sha256
import argparse
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess

KINDS = {"qa", "pr", "candidate", "feedback", "feature", "maintenance", "acceptance"}
OUTCOMES = {"passed", "ready_for_review", "draft_green", "failed", "blocked", "regression",
            "resolved", "recurrence", "needs_reconciliation", "unverified", "review_required"}
# Only the QA entry can trigger extra work. Other checks stay advisory.
CHECKS = {
    "acceptance": "verify_product_paths_at_final_commit",
    "qa": "replay_clean_archive",
    "maintenance": "compare_symptoms_and_controls",
    "pr": "reconcile_head_and_review",
    "feature": "verify_acceptance_and_controls",
    "candidate": "recheck_release_evidence",
    "feedback": "reproduce_before_repair",
}
PROBLEMS = {"failed", "blocked", "regression", "recurrence", "needs_reconciliation", "unverified",
            "review_required"}


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def scope(task):
    if task.get("repo"):
        return digest(["local", str(Path(task["repo"]).resolve())])
    return digest(["github", task["repository"].lower()])


@contextmanager
def database(path):
    path = Path(path)
    path.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Expected a local private database")
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    try:
        db = sqlite3.connect(path, timeout=10)
        try:
            with db:
                db.execute("PRAGMA trusted_schema = OFF")
                db.execute("""CREATE TABLE IF NOT EXISTS outcomes (
                    seq INTEGER PRIMARY KEY, project TEXT NOT NULL, task TEXT NOT NULL,
                    kind TEXT NOT NULL, revision TEXT NOT NULL, config TEXT NOT NULL,
                    status TEXT NOT NULL, proof TEXT NOT NULL, observed TEXT DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(project, task, revision, config, status, proof))""")
                db.execute("CREATE INDEX IF NOT EXISTS recent ON outcomes(project, seq)")
                db.execute("""CREATE TABLE IF NOT EXISTS handoffs (
                    project TEXT, anchor TEXT, kind TEXT, config TEXT,
                    remaining INTEGER, last_pass TEXT, PRIMARY KEY(project, anchor, kind, config))""")
                yield db
        finally:
            db.close()
    except sqlite3.Error as exc:
        raise ValueError("Cannot use engineering history") from exc


def learn(path, task, record):
    status = record["status"]
    if status not in OUTCOMES:
        return
    kind, revision = task["kind"], record.get("head", task["head"])
    if kind not in KINDS or not re.fullmatch("[a-f0-9]{40}", revision):
        raise ValueError("Invalid project outcome")
    project, config = scope(task), digest(task.get("map_sha256"))
    with database(path) as db:
        saved = db.execute("""INSERT OR IGNORE INTO outcomes
            (project,task,kind,revision,config,status,proof) VALUES(?,?,?,?,?,?,?)""",
            (project, digest(task), kind, revision, config, status, digest(record)))
        if saved.rowcount and status not in PROBLEMS:
            db.execute("""UPDATE handoffs SET remaining=remaining-1, last_pass=?
                WHERE project=? AND kind=? AND config=? AND remaining>0 AND last_pass IS NOT ?""",
                       (revision, project, kind, config, revision))
        db.execute("""DELETE FROM outcomes WHERE project=? AND seq NOT IN
            (SELECT seq FROM outcomes WHERE project=? ORDER BY seq DESC LIMIT 1000)""",
                   (project, project))


def recommendations(db, project, *, local_only=False):
    """Repeated problems on separate revisions need two distinct clean revisions."""
    by_map = {}
    for kind, config, revision, status in db.execute("""SELECT kind,config,revision,status
            FROM outcomes WHERE project=? ORDER BY seq DESC LIMIT 1000""", (project,)):
        revisions = by_map.setdefault((kind, config), [])
        if len(revisions) < 10:
            revisions.append((revision, status))
    pending = {}
    for key, observations in by_map.items():
        failed = {r for r, status in observations if status in PROBLEMS}
        clean = set()
        for revision, status in observations:
            if status in PROBLEMS:
                break
            clean.add(revision)
        pending[key] = min(2, len(failed)) - len(clean)
    if not local_only:
        for kind, config, count in db.execute("""SELECT kind,config,MAX(remaining) FROM handoffs
                WHERE project=? AND remaining>0 GROUP BY kind,config""", (project,)):
            pending[kind, config] = max(pending.get((kind, config), 0), count)
    return [dict(kind=kind, config=config, check=CHECKS[kind], remaining=n)
            for (kind, config), n in sorted(pending.items()) if n > 0]


def recall(path, task):
    project, config = scope(task), digest(task.get("map_sha256"))
    with database(path) as db:
        rows = db.execute("""SELECT kind,revision,status,proof,observed FROM outcomes
            WHERE project=? ORDER BY seq DESC LIMIT 12""", (project,)).fetchall()
        checks = recommendations(db, project)
        if task.get("kind"):
            checks = [x for x in checks if x["kind"] == task["kind"] and x["config"] == config]
    keys = ("kind", "revision", "status", "proof", "utc")
    return dict(recent=[dict(zip(keys, row)) for row in rows],
                checks=checks, repeat_qa=bool(task.get("kind") == "qa" and checks))


def transfer(args):
    repo = args.repo.resolve(strict=True)
    project = scope(vars(args))
    file = args.file
    if file.is_symlink() or file.resolve().is_relative_to(repo) or args.memory.resolve().is_relative_to(repo):
        raise ValueError("Use private paths outside the checkout")

    def git(*flags):
        result = subprocess.run(["git", "--no-replace-objects", "-C", str(repo), *flags],
                                env=dict(os.environ, GIT_NO_LAZY_FETCH="1"), capture_output=True,
                                timeout=15, text=True)
        if result.returncode:
            raise ValueError("Handoff requires a checkout containing the source revision on this branch")
        return result.stdout.strip()

    if Path(git("rev-parse", "--show-toplevel")).resolve() != repo:
        raise ValueError("Select the checkout root")
    if args.action == "export":
        anchor = git("rev-parse", "--verify", "HEAD^{commit}")
        with database(args.memory) as db:
            checks = recommendations(db, project, local_only=True)
        data = json.dumps(dict(schema=1, anchor=anchor, checks=checks), sort_keys=True).encode()
        with os.fdopen(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
            stream.write(data)
        return dict(checks=len(checks), sha256=sha256(data).hexdigest())

    if not file.is_file() or file.stat().st_size > 256000:
        raise ValueError("Expected a bounded handoff file")
    data = file.read_bytes()
    if sha256(data).hexdigest() != args.sha256:
        raise ValueError("Handoff digest mismatch")
    payload = json.loads(data)
    if (not isinstance(payload, dict) or set(payload) != {"schema", "anchor", "checks"}
            or type(payload["schema"]) is not int or payload["schema"] != 1
            or not isinstance(payload["anchor"], str) or not re.fullmatch("[a-f0-9]{40}", payload["anchor"])
            or not isinstance(payload["checks"], list) or len(payload["checks"]) > 1000):
        raise ValueError("Unexpected handoff")
    anchor = payload["anchor"]
    git("merge-base", "--is-ancestor", anchor, "HEAD")
    seen = set()
    with database(args.memory) as db:
        for row in payload["checks"]:
            if (not isinstance(row, dict) or set(row) != {"kind", "config", "check", "remaining"}
                    or not isinstance(row["kind"], str) or row["kind"] not in CHECKS
                    or row["check"] != CHECKS[row["kind"]]
                    or not isinstance(row["config"], str) or not re.fullmatch("[a-f0-9]{64}", row["config"])
                    or type(row["remaining"]) is not int or row["remaining"] not in (1, 2)
                    or (row["kind"], row["config"]) in seen):
                raise ValueError("Invalid handoff rule")
            seen.add((row["kind"], row["config"]))
            db.execute("""INSERT OR IGNORE INTO handoffs (project,anchor,kind,config,remaining)
                VALUES(?,?,?,?,?)""", (project, anchor, row["kind"], row["config"], row["remaining"]))
        return {"imported": db.total_changes}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("recall", "forget", "export", "import"))
    p.add_argument("--memory", type=Path, required=True)
    p.add_argument("--file", type=Path)
    p.add_argument("--sha256")
    target = p.add_mutually_exclusive_group(required=True)
    target.add_argument("--repo", type=Path)
    target.add_argument("--repository")
    args = p.parse_args()
    task = vars(args)
    if args.action in ("export", "import"):
        if not args.repo or not args.file or bool(args.sha256) != (args.action == "import"):
            p.error("Use --repo and --file. Pass the trusted --sha256 on import only.")
        return transfer(args)
    if args.file or args.sha256:
        p.error("Only export and import use handoff options")
    if args.action == "recall":
        return recall(args.memory, task)
    with database(args.memory) as db:
        db.execute("PRAGMA secure_delete = ON")
        db.execute("DELETE FROM handoffs WHERE project=?", (scope(task),))
        return {"removed": db.execute("DELETE FROM outcomes WHERE project=?", (scope(task),)).rowcount}


if __name__ == "__main__":
    try:
        print(json.dumps(main()))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise SystemExit(str(exc)) from exc
