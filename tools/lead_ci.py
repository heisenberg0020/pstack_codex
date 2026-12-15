"""Read GitHub CI and review facts for one pull request at one exact head."""
import json
import os
import re
import subprocess


# Keep the PR facts, review threads and commit identity in each page. The vendor
# watcher's gh pr checks fast path does not return the SHA it evaluated.
QUERY = """
query LeadCI($owner: String!, $repo: String!, $number: Int!,
             $threads: Boolean!, $checks: Boolean!,
             $threadsAfter: String, $checksAfter: String) {
  repository(owner: $owner, name: $repo) {
    nameWithOwner
    pullRequest(number: $number) {
      number state headRefOid isDraft mergeable mergeStateStatus reviewDecision
      reviewThreads(first: 100, after: $threadsAfter) @include(if: $threads) {
        totalCount
        pageInfo { hasNextPage endCursor }
        nodes { id isResolved }
      }
      commits(last: 1) {
        nodes {
          commit {
            oid
            statusCheckRollup {
              state
              contexts(first: 100, after: $checksAfter) @include(if: $checks) {
                totalCount
                pageInfo { hasNextPage endCursor }
                nodes {
                  __typename
                  ... on CheckRun { id status conclusion }
                  ... on StatusContext { id state }
                }
              }
            }
          }
        }
      }
    }
  }
}
"""

REPOSITORY = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}/[a-zA-Z0-9_.-]{1,100}")
SHA = re.compile(r"[a-fA-F0-9]{40}")
STATUS_STATES = {"SUCCESS": "passed", "EXPECTED": "pending", "PENDING": "pending",
                 "ERROR": "failed", "FAILURE": "failed"}
CHECK_CONCLUSIONS = {"SUCCESS": "passed", "NEUTRAL": "skipped", "SKIPPED": "skipped",
                     "ACTION_REQUIRED": "action_required", "CANCELLED": "failed", "FAILURE": "failed",
                     "STALE": "failed", "STARTUP_FAILURE": "failed", "TIMED_OUT": "failed"}
CHECK_PENDING = {"IN_PROGRESS", "PENDING", "QUEUED", "REQUESTED", "WAITING"}


class InspectionError(RuntimeError):
    """GitHub did not supply a complete, understood result."""


def repair_state(snapshot, head):
    """Gate local work without hiding a failed check in the raw observation."""
    if snapshot["head"] != head:
        return "blocked"
    if snapshot.get("pending_checks") or snapshot.get("action_required"):
        return "pending"
    return snapshot["state"]


def _read_page(owner, repo, number, active, cursors):
    command = ["gh", "api", "--hostname", "github.com", "--method", "POST", "graphql",
               "-f", f"query={QUERY}", "-f", f"owner={owner}", "-f", f"repo={repo}",
               "-F", f"number={number}"]
    for name in ("threads", "checks"):
        command.extend(["-F", f"{name}={'true' if name in active else 'false'}"])
        if name in cursors and name in active:
            command.extend(["-f", f"{name}After={cursors[name]}"])
    return _graphql(command)


def _api(command):
    try:
        response = subprocess.run(command, check=True, capture_output=True, text=True,
                                  stdin=subprocess.DEVNULL, timeout=15,
                                  env={**os.environ, "GH_PROMPT_DISABLED": "1"})
        data = json.loads(response.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise InspectionError("GitHub PR query failed") from None
    if not isinstance(data, dict):
        raise InspectionError("GitHub PR query failed")
    return data


def _graphql(command):
    data = _api(command)
    if data.get("errors"):
        raise InspectionError("GitHub PR query failed")
    return data


def _workflow(repository, run_id, head):
    run = _api(["gh", "api", "--hostname", "github.com", "--method", "GET",
                f"repos/{repository}/actions/runs/{run_id}"])
    if (type(run["id"]) is not int or run["id"] != run_id or run["head_sha"] != head
            or run["repository"]["full_name"].lower() != repository.lower()):
        raise InspectionError("Mismatched GitHub Actions run")
    status, conclusion = run["status"], run["conclusion"]
    if status == "completed":
        if conclusion not in {c.lower() for c in CHECK_CONCLUSIONS}:
            raise InspectionError("Unknown GitHub Actions conclusion")
    elif status not in {"queued", "requested", "waiting", "pending", "in_progress"} or conclusion is not None:
        raise InspectionError("Unknown GitHub Actions status")
    return dict(id=run_id, status=status, conclusion=conclusion)


THREAD_QUERY = """
query LeadThreads($owner: String!, $repo: String!, $number: Int!) {
  repository(owner: $owner, name: $repo) {
    nameWithOwner
    pullRequest(number: $number) {
      number headRefOid state
      reviewThreads(first: 100) {
        totalCount
        nodes {
          id isResolved isOutdated path line diffSide
          comments(first: 1) {
            totalCount
            nodes {
              id body author {login}
              commit {oid} originalCommit {oid}
              pullRequestReview {id}
            }
          }
        }
      }
    }
  }
}
"""


def open_threads(target, expected):
    """Fetch inline evidence only when requested, separately from routine CI polling."""
    owner, repo = target["repository"].split("/")
    result = _graphql(["gh", "api", "--hostname", "github.com", "--method", "POST", "graphql",
                       "-f", f"query={THREAD_QUERY}", "-f", f"owner={owner}", "-f", f"repo={repo}",
                       "-F", f"number={target['pr']}"])
    repository = result["data"]["repository"]
    pr = repository["pullRequest"]
    connection = pr["reviewThreads"]
    nodes = connection["nodes"]
    if (repository["nameWithOwner"].lower() != target["repository"].lower()
            or pr["number"] != target["pr"] or pr["state"] != "OPEN"
            or pr["headRefOid"] != target["head"] or not isinstance(nodes, list)
            or len(nodes) != connection["totalCount"] or len({n["id"] for n in nodes}) != len(nodes)
            or any(type(node["isResolved"]) is not bool for node in nodes)):
        raise InspectionError("Mismatched or incomplete PR threads")
    active = [node for node in nodes if not node["isResolved"]]
    if len(active) != expected:
        raise InspectionError("Review threads changed during inspection")
    return active


def _check_kind(node):
    match node["__typename"]:
        case "StatusContext":
            return STATUS_STATES[node["state"]]
        case "CheckRun":
            if node["status"] in CHECK_PENDING:
                return "pending"
            if node["status"] == "COMPLETED":
                return CHECK_CONCLUSIONS[node["conclusion"]]
    raise InspectionError("Unknown GitHub check result")


def _open_facts(pr):
    draft, mergeable, merge, review = (pr[key] for key in
                                       ("isDraft", "mergeable", "mergeStateStatus", "reviewDecision"))
    if (type(draft) is not bool or mergeable not in {"CONFLICTING", "MERGEABLE", "UNKNOWN"}
            or merge not in {"BEHIND", "BLOCKED", "CLEAN", "DIRTY", "DRAFT", "HAS_HOOKS",
                             "UNKNOWN", "UNSTABLE"}
            or review not in {None, "APPROVED", "CHANGES_REQUESTED", "REVIEW_REQUIRED"}):
        raise InspectionError("Unknown GitHub PR state")
    return draft, mergeable, merge, review


def _accumulate(connection, name, rows, cursors, totals):
    total, nodes, pagination = (connection[key] for key in ("totalCount", "nodes", "pageInfo"))
    if (type(total) is not int or total < 0 or total != totals.setdefault(name, total)
            or not isinstance(nodes, list) or type(pagination["hasNextPage"]) is not bool):
        raise InspectionError("Incomplete GitHub PR results")
    for node in nodes:
        identity = node["id"]
        if not isinstance(identity, str) or not identity or identity in rows:
            raise InspectionError("Incomplete GitHub PR results")
        if name == "checks":
            rows[identity] = _check_kind(node)
        else:
            if type(node["isResolved"]) is not bool:
                raise InspectionError("Unknown GitHub review thread state")
            rows[identity] = node["isResolved"]
    if pagination["hasNextPage"]:
        cursor = pagination["endCursor"]
        if not nodes or not isinstance(cursor, str) or not cursor or cursor == cursors.get(name):
            raise InspectionError("Incomplete GitHub PR results")
        cursors[name] = cursor
        return True
    if len(rows) != total:
        raise InspectionError("Incomplete GitHub PR results")
    return False


def inspect_pr(repository: str, number: int, expected_head: str, *, inspect_draft=False, run_id=None) -> dict:
    """Return a fresh, read-only snapshot or raise on an unverified query.

    Counts are null if inspection stopped before collecting all pages.
    `passed` requires a successful rollup and check at the expected head,
    with GitHub's clear merge state and no outstanding review requirement.
    A pinned workflow run can block an otherwise green PR, never replace the checks.
    """
    if (not isinstance(repository, str) or not REPOSITORY.fullmatch(repository)
            or repository.split("/")[1] in {".", ".."}
            or run_id is not None and (type(run_id) is not int or run_id < 1)
            or type(number) is not int or not 1 <= number <= 2_147_483_647
            or not isinstance(expected_head, str) or not SHA.fullmatch(expected_head)):
        raise ValueError("Expected a GitHub owner/repo, positive PR number and full commit SHA")
    owner, repo = repository.split("/")
    expected_head = expected_head.lower()
    result = dict(head=None, checks=None, pending_checks=None, failed_checks=None,
                  passed_checks=None, skipped_checks=None, unresolved_threads=None)

    def verdict(state, reason):
        return dict(result, state=state, reason=reason)

    rows = {"threads": {}, "checks": {}}
    active = set(rows)
    cursors, totals = {}, {}
    first_facts = None
    try:
        for _ in range(20):
            response = _read_page(owner, repo, number, active, cursors)
            target = response["data"]["repository"]
            pr = target["pullRequest"]
            if (target["nameWithOwner"].lower() != repository.lower()
                    or type(pr["number"]) is not int or pr["number"] != number):
                raise InspectionError("GitHub returned a different pull request")
            head = pr["headRefOid"]
            if not isinstance(head, str) or not SHA.fullmatch(head):
                return verdict("blocked", "head_unavailable")
            result["head"] = head.lower()
            if result["head"] != expected_head:
                return verdict("blocked", "head_changed")
            if pr["state"] in {"MERGED", "CLOSED"}:
                state = pr["state"].lower()
                return verdict(state, f"pr_{state}")
            if pr["state"] != "OPEN":
                raise InspectionError("Unknown GitHub PR state")
            draft, mergeable, merge, review = _open_facts(pr)
            if (draft or merge == "DRAFT") and not inspect_draft:
                return verdict("blocked", "draft_pr")
            if mergeable == "CONFLICTING" or merge == "DIRTY":
                return verdict("blocked", "merge_conflicts")

            commits = pr["commits"]["nodes"]
            if not isinstance(commits, list) or len(commits) != 1:
                return verdict("blocked", "head_commit_unavailable")
            commit = commits[0]["commit"]
            if commit["oid"] != expected_head:
                return verdict("blocked", "check_commit_mismatch")
            rollup = commit["statusCheckRollup"]
            rollup_state = rollup["state"] if rollup is not None else None
            if rollup is not None and rollup_state not in STATUS_STATES:
                raise InspectionError("Unknown GitHub check result")
            facts = (mergeable, merge, review, rollup_state, draft)
            if first_facts is None:
                first_facts = facts
            elif facts != first_facts:
                return verdict("pending", "snapshot_changed")

            for name, connection in [("threads", pr.get("reviewThreads")),
                                     ("checks", rollup.get("contexts") if rollup is not None else None)]:
                if name not in active:
                    continue
                if name == "checks" and rollup is None:
                    active.remove(name)
                elif not _accumulate(connection, name, rows[name], cursors, totals):
                    active.remove(name)
            if not active:
                break
        else:
            raise InspectionError("GitHub PR results exceeded the page limit")
        if run_id is not None:
            result["workflow"] = _workflow(repository, run_id, expected_head)
    except (AttributeError, KeyError, TypeError, IndexError):
        raise InspectionError("Malformed GitHub PR results") from None

    result.update(checks=len(rows["checks"]),
                  unresolved_threads=list(rows["threads"].values()).count(False))
    checks = list(rows["checks"].values())
    for kind in ("pending", "failed", "passed", "skipped"):
        result[f"{kind}_checks"] = checks.count(kind)
    result["pending_checks"] += checks.count("action_required")
    outcome = result["workflow"]["conclusion"] if run_id is not None else None
    if "action_required" in checks or outcome == "action_required":
        result["action_required"] = True
    if result["unresolved_threads"] or review in {"CHANGES_REQUESTED", "REVIEW_REQUIRED"}:
        result["checks_passed"] = ((run_id is None or outcome == "success")
                                   and rollup_state == "SUCCESS" and result["passed_checks"] > 0
                                   and not result["failed_checks"] and not result["pending_checks"])
        return verdict("review_required", "unresolved_threads" if result["unresolved_threads"] else review.lower())
    if result["failed_checks"] or outcome == "failure":
        return verdict("failed", "checks_failed")
    if result.get("action_required"):
        return verdict("pending", "action_required")
    if run_id is not None and outcome != "success":
        if outcome is None:
            return verdict("pending", "workflow_pending")
        return verdict("blocked", "workflow_success_unverified")
    if rollup_state in {"ERROR", "FAILURE"}:
        return verdict("failed", "checks_failed")
    if not checks:
        return verdict("pending", "checks_missing")
    if result["pending_checks"] or rollup_state in {"EXPECTED", "PENDING"}:
        return verdict("pending", "checks_pending")
    if rollup_state != "SUCCESS" or not result["passed_checks"]:
        return verdict("blocked", "checks_success_unverified")
    if draft or merge == "DRAFT":
        return verdict("draft_green", "draft_checks_passed")
    if merge == "UNKNOWN" or mergeable == "UNKNOWN":
        return verdict("pending", "mergeability_unknown")
    if merge != "CLEAN" or mergeable != "MERGEABLE":
        return verdict("blocked", "github_merge_gate")
    return verdict("passed", "checks_passed")
