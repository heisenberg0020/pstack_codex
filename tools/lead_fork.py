"""Inspect a contribution to a GitHub upstream. Only the private evidence directory is updated."""
import argparse
from datetime import UTC, datetime
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lead_ci
from benny_intake import coordinates
from lead_ci import _graphql, SHA
from lead_feedback import require
from lead_pr import _bind, _save


def query(body, **variables):
    command = ["gh", "api", "--hostname", "github.com", "graphql", "-f", "query=" + body]
    for key, value in variables.items():
        command.extend(["-F" if type(value) is int else "-f", f"{key}={value}"])
    return _graphql(command)["data"]


def repo_vars(args):
    owner, name = args.repository.split("/")
    return dict(owner=owner, name=name)


def snapshot(args):
    pr = """pullRequest(number:$number) {
        number state isDraft updatedAt baseRefName baseRefOid headRefName headRefOid
        headRepository { nameWithOwner } reviewDecision
        commits(last:1) { nodes { commit { oid statusCheckRollup { state } } } }
    }""" if args.pr else ""
    fork_owner, fork_name = args.fork.split("/")
    variables = dict(repo_vars(args), forkOwner=fork_owner, forkName=fork_name, ref="refs/heads/" + args.branch)
    if args.pr:
        variables["number"] = args.pr
    data = query("""query ForkFacts($owner:String!,$name:String!,$forkOwner:String!,$forkName:String!,
                 $ref:String!""" + (",$number:Int!" if args.pr else "") + """) {
      upstream: repository(owner:$owner,name:$name) {
        nameWithOwner hasDiscussionsEnabled defaultBranchRef { name target { oid } }
        """ + pr + """
      }
      fork: repository(owner:$forkOwner,name:$forkName) {
        nameWithOwner parent { nameWithOwner } ref(qualifiedName:$ref) { target { oid } }
      }
    }""", **variables)
    upstream, fork = data["upstream"], data["fork"]
    base = upstream["defaultBranchRef"]
    require(upstream["nameWithOwner"].lower() == args.repository == fork["parent"]["nameWithOwner"].lower()
            and fork["nameWithOwner"].lower() == args.fork, "Fork 与上游不匹配")
    head = fork["ref"]["target"]["oid"] if fork["ref"] else None
    facts = dict(base=base["target"]["oid"], branch=base["name"], remote_head=head,
                 discussions=upstream["hasDiscussionsEnabled"])
    if args.pr:
        p = upstream["pullRequest"]
        require(p["number"] == args.pr and p["headRefName"] == args.branch
                and p["headRepository"]["nameWithOwner"].lower() == args.fork
                and p["baseRefName"] == facts["branch"] and p["baseRefOid"] == facts["base"]
                and p["headRefOid"] == head, "PR 的来源、目标或提交不匹配")
        latest = p["commits"]["nodes"][0]["commit"]
        require(latest["oid"] == head, "CI 与 PR 提交不匹配")
        facts.update(pr=args.pr, state=p["state"], draft=p["isDraft"], updated=p["updatedAt"],
                     ci=(latest["statusCheckRollup"] or {}).get("state"), decision=p["reviewDecision"])
    return facts


def pages(read):
    result, seen, total, after = [], set(), None, {}
    for _ in range(10):
        page = read(**after)
        count = page["totalCount"]
        if total is None:
            total = count
        require(count == total and type(count) is int and 0 <= count <= 1000,
                "分页期间条目有变化或超过 1000 项，请缩小范围")
        for node in page["nodes"]:
            require(node["id"] and node["id"] not in seen, "分页结果重复")
            result.append(node)
            seen.add(node["id"])
        info = page["pageInfo"]
        if info["hasNextPage"] is False:
            require(len(result) == total, "分页结果不完整")
            return result
        cursor = info["endCursor"]
        require(cursor and page["nodes"] and cursor != after.get("after"), "分页游标无效")
        after = dict(after=cursor)
    raise ValueError("分页超过上限")


def duplicates(args, discussions):
    matches = []
    for kind in ["issue", "pr"] + (["discussion"] if discussions else []):
        search = f'repo:{args.repository} "{args.query}"'
        if kind == "discussion":
            category, count = "DISCUSSION", "discussionCount"
        else:
            category, count = "ISSUE", "issueCount"
            search += f" is:{kind} in:title,body,comments"
        selection = "... on Discussion { id title number url closed }" if kind == "discussion" else (
            "... on Issue { id title number url state } ... on PullRequest { id title number url state }")
        gql = """query ForkSearch($term:String!,$after:String) {
          search(query:$term,type:%s,first:100,after:$after) {
            totalCount:%s pageInfo { endCursor hasNextPage } nodes { %s }
          }
        }""" % (category, count, selection)
        for row in pages(lambda **kw: query(gql, term=search, **kw)["search"]):
            prefix = {"issue": "issues", "pr": "pull", "discussion": "discussions"}[kind]
            require(type(row["number"]) is int and row["url"].lower() ==
                    f"https://github.com/{args.repository}/{prefix}/{row['number']}", "搜索返回了其他仓库或类型")
            if kind == "pr" and row["number"] == args.pr:
                continue
            matches.append(dict(kind=kind, **row))
    return matches


COMMENT = "id body url updatedAt author { login }"
CONNECTIONS = {
    "reviews": COMMENT + " state commit { oid }",
    "comments": COMMENT,
    "reviewThreads": """id isResolved isOutdated path line comments(first:20) {
        totalCount nodes { """ + COMMENT + """ commit { oid } originalCommit { oid } }
    }""",
}


def feedback(args, facts):
    entries = {}
    for kind, selection in CONNECTIONS.items():
        gql = """query ForkReview($owner:String!,$name:String!,$number:Int!,$after:String) {
          repository(owner:$owner,name:$name) {
            pullRequest(number:$number) {
              headRefOid baseRefOid
              rows:%s(first:100,after:$after) {
                totalCount pageInfo { endCursor hasNextPage } nodes { %s }
              }
            }
          }
        }""" % (kind, selection)

        def read(**after):
            pr = query(gql, **repo_vars(args), number=args.pr, **after)["repository"]["pullRequest"]
            require(pr["headRefOid"] == facts["head"] and pr["baseRefOid"] == facts["base"],
                    "评审读取期间版本发生变化")
            return pr["rows"]

        for row in pages(read):
            if kind == "reviewThreads":
                comments = row["comments"]
                if len(comments["nodes"]) < comments["totalCount"]:
                    thread_query = """query ForkReplies($thread:ID!,$after:String) {
                      node(id:$thread) { ... on PullRequestReviewThread {
                        comments(first:100,after:$after) {
                          totalCount pageInfo { endCursor hasNextPage }
                          nodes { """ + COMMENT + """ commit { oid } originalCommit { oid } }
                        }
                      } }
                    }"""
                    all_rows = pages(lambda **kw: query(thread_query, thread=row["id"], **kw)["node"]["comments"])
                    require(len(all_rows) == comments["totalCount"] and all_rows[:20] == comments["nodes"],
                            "行评讨论发生变化")
                    comments["nodes"] = all_rows
                require(0 < len(comments["nodes"]) == comments["totalCount"], "缺少行评")
            entries[row["id"]] = dict(kind=kind, **row)
    return entries


def git(cwd, *argv, allowed=(0,), **variables):
    env = {k: os.environ[k] for k in ("PATH", "HOME", "GH_CONFIG_DIR", "GH_TOKEN", "GITHUB_TOKEN")
           if k in os.environ}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
               GIT_NO_LAZY_FETCH="1", **variables)
    proc = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *argv], cwd=cwd, env=env,
                          capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
    require(proc.returncode in allowed, f"Git {argv[0]} 失败，请核对分支、提交、网络权限和 Git 版本")
    return proc.stdout, proc.returncode


def local_head(args):
    origin = git(args.repo, "config", "--local", "--get", "remote.origin.url")[0].decode().strip().lower()
    require(origin.removesuffix(".git") in ("https://github.com/" + args.fork, "git@github.com:" + args.fork),
            "本地 origin 与 Fork 不匹配")
    return git(args.repo, "rev-parse", "--verify", "refs/heads/" + args.branch + "^{commit}")[0].decode().strip()


def resolve_text(run, tmp, spec, ancestor, base, head, tree, conflicts):
    """Only replace unambiguous same-path text conflicts in the temporary index."""
    require(conflicts and spec.stat().st_size <= 4 * 1024 * 1024, "无冲突或解决文件过大")
    request = json.loads(spec.read_text(encoding="utf-8"))
    require(isinstance(request, dict) and request.get("base") == base and request.get("head") == head,
            "冲突解决方案的提交与本轮不符")
    files = request.get("files")
    require(isinstance(files, dict) and sorted(files) == conflicts, "请仅提供全部冲突文件")
    run("read-tree", tree)
    scratch = Path(tmp) / "resolution.txt"
    for name, text in files.items():
        require(isinstance(text, str) and "\0" not in text and
                not re.search(r"(?m)^(?:<{7}|={7}|>{7}|\|{7})", text), "内容非文本或仍有冲突标记")
        modes = set()
        for rev in (ancestor, base, head, tree):
            entry = run("ls-tree", "-z", rev, "--", ":(literal)" + name)[0]
            meta, _, filename = entry.partition(b"\t")
            require(filename == name.encode() + b"\0", "仅支持两侧均修改同名文件的冲突")
            mode, kind, oid = meta.decode().split()
            require(kind == "blob" and mode in ("100644", "100755"), "只接受普通文件")
            modes.add(mode)
            require(int(run("cat-file", "-s", oid)[0]) <= 4 * 1024 * 1024, "原文件过大")
            require("\0" not in run("cat-file", "blob", oid)[0].decode("utf-8"), "不支持二进制冲突")
        require(len(modes) == 1, "文件权限变化需要独立复核")
        scratch.write_bytes(text.encode("utf-8"))
        blob = run("hash-object", "-w", "--no-filters", str(scratch))[0].decode().strip()
        run("update-index", "--cacheinfo", f"{mode},{blob},{name}")
    return run("write-tree")[0].decode().strip()


def local_comparison(repo: Path, base: str, head: str) -> dict:
    """Compare pinned commits offline. Only the temporary Git object store is writable."""
    merge, _ = _trial(repo.resolve(strict=True), base, head)
    return dict(target=dict(base=base.lower(), head=head.lower(), local_head=head.lower()), merge=merge)


def trial(args, facts):
    refs = [(args.repository, facts["branch"]), (args.fork, args.branch)]
    return _trial(args.repo, facts["base"], facts["head"], refs=refs, resolution=args.resolution)


def _trial(repo, base, head, *, refs=None, resolution=None):
    require(all(isinstance(s, str) and SHA.fullmatch(s) for s in (base, head)), "缺少对应分支的完整提交号")
    base, head = base.lower(), head.lower()
    with TemporaryDirectory(prefix="fork-merge-") as tmp:
        git(tmp, "init", "--bare", "--template=")
        env = {}
        if repo:
            source = git(repo, "rev-parse", "--path-format=absolute", "--git-path", "objects")[0]
            objects = source.decode().strip()
            require(os.pathsep not in objects, "Git 对象库路径包含分隔符")
            env["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = objects
            # Alternates share objects, but not the grafts that stop history traversal.
            shallow = Path(git(repo, "rev-parse", "--path-format=absolute",
                               "--git-path", "shallow")[0].decode().strip())
            if shallow.exists():
                commits = shallow.read_text().splitlines()
                require(commits and all(SHA.fullmatch(c) for c in commits), "浅克隆边界无效")
                (Path(tmp) / "shallow").write_text("\n".join(commits) + "\n")

        def run(*command, **kw):
            return git(tmp, *command, **kw, **env)

        for index, sha in enumerate((base, head)):
            kind, missing = run("cat-file", "-t", sha, allowed=(0, 1, 128))
            if missing:
                require(refs is not None, "本地缺少指定提交，无法离线试合并")
                slug, ref = refs[index]
                run("-c", "credential.helper=!gh auth git-credential", "fetch", "--no-tags",
                    "--no-recurse-submodules", f"https://github.com/{slug}.git", "refs/heads/" + ref)
                require(run("rev-parse", "FETCH_HEAD")[0].decode().strip() == sha, "获取期间提交已变化")
            else:
                require(kind.strip() == b"commit", "请使用提交号，不接受标签、目录或文件对象")

        output, code = run("merge-base", base, head, allowed=(0, 1))
        require(not code, "当前历史中没有共同祖先。浅克隆请补全历史或仅检查远端分支。")
        ancestor = output.decode().strip()

        def changed(old, new):
            fields = run("diff", "--no-renames", "--name-only", "-z", old, new)[0].decode().split("\0")
            return sorted(filter(None, fields))

        raw, conflict = run("merge-tree", "--write-tree", "--name-only", "--no-messages", "-z",
                            base, head, allowed=(0, 1))
        tree, *paths = raw.decode().split("\0")
        conflicts = sorted(filter(None, paths))
        require(SHA.fullmatch(tree) and bool(conflicts) == bool(conflict), "无法确认试合并结果")
        upstream = changed(ancestor, base)
        own = changed(ancestor, head)
        result = dict(ancestor=ancestor, behind=ancestor != base, upstream=upstream, topic=own,
                      overlap=sorted(set(own) & set(upstream)), conflicts=conflicts)
        if resolution:
            tree = resolve_text(run, tmp, resolution, ancestor, base, head, tree, conflicts)
            result.update(resolved=conflicts, conflicts=[])
        elif conflicts:
            return result, None
        result.update(tree=tree, integrated=changed(base, tree))
        if refs is None:
            return result, None
        patch = run("diff", "--binary", "--full-index", "--no-ext-diff", "--no-textconv", base, tree)[0]
        return result, patch


def inspect(args, previous):
    facts = snapshot(args)
    local = local_head(args) if args.repo else None
    head = facts["remote_head"] if args.pr else local or facts["remote_head"]
    matches = duplicates(args, facts["discussions"])
    target = dict(facts, head=head, local_head=local)
    entries = feedback(args, target) if args.pr else {}
    merge, patch = trial(args, target)
    checks = lead_ci.inspect_pr(args.repository, args.pr, head, inspect_draft=True,
                                run_id=args.run_id) if args.inspect_ci else None
    require(snapshot(args) == facts and (not args.repo or local_head(args) == local),
            "检查期间分支或 PR 发生变化，请重新检查")
    before = previous.get("feedback", {})
    delta = dict(added=sorted(entries.keys() - before.keys()), removed=sorted(before.keys() - entries.keys()),
                 edited=sorted(k for k in entries.keys() & before.keys() if entries[k] != before[k]))
    unresolved = [k for k, item in entries.items() if item["kind"] == "reviewThreads" and not item["isResolved"]]
    old = previous.get("target", {})
    attention = {}
    for key in unresolved:
        thread = entries[key]
        if thread["isOutdated"]:
            attention[key] = "旧版本未解决"
        elif len(thread["comments"]["nodes"]) > 1:
            attention[key] = "已有讨论，核对整条对话"
        else:
            attention[key] = "当前行评未解决"
    for key in delta["added"] + delta["edited"]:
        item = entries[key]
        if item["kind"] == "comments":
            attention[key] = "PR 会话更新"
        elif item["kind"] == "reviews":
            current = (item.get("commit") or {}).get("oid") == head
            attention[key] = "本次提交评审" if current else "其他提交或未定位评审"
    moved = [k for k in ("branch", "base", "head") if old and target[k] != old[k]]
    changed = previous.get("merge", {}).get("tree") != merge.get("tree")
    report = dict(target=target, matches=matches, merge=merge, feedback=entries, changes=delta,
                  unresolved=unresolved, attention=attention, moved=moved,
                  recheck=bool(moved) or not previous or changed)
    if checks is not None:
        report["checks"] = checks
    return report, patch


def run(args):
    coordinates(args.repository, args.pr if args.pr is not None else 1)
    require(re.fullmatch(r"[\w .+/-]{1,100}", args.query) and args.query.strip(), "请核对公开检索词")
    if args.scan:
        upstream = query("""query Scan($owner:String!,$name:String!) {
            repository(owner:$owner,name:$name) { nameWithOwner hasDiscussionsEnabled }
        }""", **repo_vars(args))["repository"]
        require(upstream["nameWithOwner"].lower() == args.repository, "上游仓库不匹配")
        return dict(matches=duplicates(args, upstream["hasDiscussionsEnabled"]))
    coordinates(args.fork, 1)
    require(args.repository != args.fork and re.fullmatch(r"[\w-][\w./-]{0,180}", args.branch),
            "请核对上游、Fork 和分支")
    git(None, "check-ref-format", "refs/heads/" + args.branch)
    require(not args.out.is_symlink(), "请使用私有目录")
    out = args.out.resolve()
    if args.repo:
        args.repo = args.repo.resolve(strict=True)
        require(not out.is_relative_to(args.repo), "证据目录应在检出目录外")
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(not out.stat().st_mode & 0o077, "证据目录须仅本人可读写")
    with os.fdopen(os.open(out / "fork.lock", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        scope = dict(repository=args.repository, fork=args.fork, query=args.query, branch=args.branch)
        binding, latest = out / "target.json", out / "latest.json"
        require(binding.exists() or all(p.name == "fork.lock" for p in out.iterdir()), "请使用空的证据目录")
        _bind(binding, scope)
        # A crash between writing the round and refreshing latest.json must not lose a PR binding.
        history = list(out.glob("round-*.json"))
        previous = {}
        if history:
            last = out / f"round-{len(history):04d}.json"
            require(not last.is_symlink(), "历史记录不能使用符号链接")
            previous = json.loads(last.read_text())
            require(previous["round"] == len(history), "历史记录编号不匹配")
        require(not latest.is_symlink() and (history or not latest.exists()), "缺少历史记录")
        if previous.get("target", {}).get("pr"):
            require(args.pr == previous["target"]["pr"], "不能更换或移除已绑定的 PR")
        report, patch = inspect(args, previous)
        report.update(round=previous.get("round", 0) + 1, checked=datetime.now(UTC).isoformat())
        if patch:
            digest = sha256(patch).hexdigest()
            path = out / (digest + ".patch")
            if not path.exists():
                with path.open("xb") as f:
                    f.write(patch)
            require(not path.is_symlink() and path.read_bytes() == patch, "已有补丁被修改")
            report["patch"] = path.name
        _bind(out / f"round-{report['round']:04d}.json", report)
        _save(latest, report)
        return report


def checklist(report):
    lines = [f"关键词命中 {len(report['matches'])} 条记录，仍需核对认领情况。"]
    for row in report["matches"][:5 if "target" in report else None]:
        title = json.dumps(row["title"][:100], ensure_ascii=False)
        lines.append(f"  {row['kind']} #{row['number']} {title}  {row['url']}")
    if "target" not in report:
        return "\n".join(lines)
    target, merge = report["target"], report["merge"]
    change = "上游更新" if "base" in report["moved"] else "上游"
    lines.append(f"{change} {target['base'][:9]}，主题分支 {target['head'][:9]}。")
    if target["local_head"] and target["remote_head"] and target["local_head"] != target["remote_head"]:
        lines.append("本地与远端分支不同，本轮使用" + ("远端 PR。" if target.get("pr") else "本地提交。"))
    if merge["behind"]:
        lines.append(f"主题分支未包含上游最新提交，双方都改过 {len(merge['overlap'])} 个文件。")
        if merge["overlap"]:
            lines.append("优先核对双方改动 " + json.dumps(merge["overlap"][:8], ensure_ascii=False))
    if merge["conflicts"]:
        lines.append("需手动处理冲突 " + json.dumps(merge["conflicts"], ensure_ascii=False))
    elif not report.get("patch"):
        lines.append("试合并后与上游无差异，请核对是否已有同等改动。")
    else:
        note = "请在新基线上复测" if report["recheck"] else "本轮版本未变，沿用上次待办"
        state = "已应用候选冲突解决方案" if merge.get("resolved") else "试合并无冲突"
        lines.append(f"{state}，涉及 {len(merge['integrated'])} 个文件，{note}。")
    if target.get("pr"):
        d = report["changes"]
        checks = report.get("checks")
        ci = f"{checks['state']} ({checks['reason']})" if checks else target["ci"] or "未知"
        lines.append(f"PR #{target['pr']} {target['state']}，CI {ci}，"
                     f"评审 {target['decision'] or '待核对'}，新增 {len(d['added'])} 项，"
                     f"变更 {len(d['edited'])} 项，未解决 {len(report['unresolved'])} 个行评线程。")
        if checks and checks.get("action_required"):
            lines.append("GitHub 等待人工操作，处理后请重新查询同一提交。")
        for key, reason in list(report["attention"].items())[:5]:
            entry = report["feedback"][key]
            if entry["kind"] == "reviewThreads":
                entry = entry["comments"]["nodes"][-1]
            lines.append(f"  {reason}  {json.dumps(entry['url'], ensure_ascii=False)}")
    return "\n".join(lines)


def parse(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--scan", action="store_true", help="Search upstream before creating a fork")
    parser.add_argument("--repository", type=str.lower, required=True)
    parser.add_argument("--fork", type=str.lower)
    parser.add_argument("--branch")
    parser.add_argument("--query", required=True, help="Public search phrase sent to GitHub")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--interval", type=int, default=60, help="Seconds between completed rounds")
    parser.add_argument("--pr", type=int)
    parser.add_argument("--inspect-ci", action="store_true", help="Read check details for the exact PR head")
    parser.add_argument("--run-id", type=int, help="Include a pinned Actions workflow run in CI inspection")
    parser.add_argument("--resolution", type=Path, help="Pinned JSON with resolved text for all conflicted files")
    parser.add_argument("--repo", type=Path, help="Local clone of the fork, with the topic branch")
    args = parser.parse_args(argv)
    if not 1 <= args.rounds <= 1440 or not 30 <= args.interval <= 3600:
        parser.error("Use 1–1440 rounds and 30–3600 seconds between rounds")
    if args.run_id is not None:
        if args.run_id < 1:
            parser.error("Use a positive workflow run ID")
        args.inspect_ci = True
    if args.inspect_ci and not args.pr:
        parser.error("CI inspection requires --pr")
    if args.scan:
        if args.rounds != 1 or any(x is not None for x in
                                   (args.repo, args.fork, args.branch, args.out, args.pr, args.resolution)):
            parser.error("--scan takes only --repository and --query")
    elif not (args.fork and args.branch and args.out):
        parser.error("Provide --fork --branch --out or use --scan")
    return args


def follow(args):
    if args.scan:
        print(checklist(run(args)), flush=True)
        return
    stop = args.out / "STOP"
    for index in range(args.rounds):
        remaining = args.interval if index else 0
        while remaining and not stop.exists():
            delay = min(remaining, 5)
            time.sleep(delay)
            remaining -= delay
        if stop.exists():
            print("已停止跟踪，本轮未查询。", flush=True)
            return
        report = run(args)
        print(f"第 {report['round']} 轮\n{checklist(report)}", flush=True)
        if report["target"].get("state") in {"MERGED", "CLOSED"}:
            return


if __name__ == "__main__":
    os.umask(0o077)
    try:
        follow(parse())
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError, KeyError, TypeError, IndexError,
            AttributeError) as exc:
        sys.exit(f"检查未完成，请核对 GitHub 访问权限、仓库和提交。{exc}")
