"""Trace a proposed change through a committed product and recall local decisions."""
import argparse
from bisect import bisect_left
from collections import defaultdict
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from engineering_lab_env import check_disclosure, PRIVATE, require, tested_path
from engineering_memory import database, scope
from project_qa import fields, number, unique_fields

FACETS = ("entry", "action", "state")
ID = re.compile(r"[a-zA-Z][a-zA-Z0-9_.-]{0,79}")
DOCS = {".md", ".rst", ".mdx"}
SOURCE = {".ts", ".js", ".mjs", ".cjs", ".tsx", ".jsx", ".html", ".vue", ".svelte", ".py",
          ".go", ".rs", ".java", ".kt", ".cs", ".swift", ".rb", ".php", ".dart"}
EXCLUDED = {"dist", "build", "vendor", "fixtures", "__tests__", "coverage", "node_modules"}
HANDLER = re.compile(r"\b(?:open|show|launch|load|save|play|pause|resume|edit|read|reset|write|mount|"
                     r"toggle|export|import|restore|update|render|navigate|visit|persist|handle)"
                     r"[A-Z_][a-zA-Z_0-9]{1,60}(?=\s*[(,;)\]}])|\b(?:local|session)Storage\.[gs]etItem\b")
STATE = re.compile(r"(?:load|save|reset|write|restore|persist|update|localStorage|sessionStorage)")
DECLARED = re.compile(r"\b(?:function|def|fn|const|let|func|fun)\s+([a-zA-Z_]\w*)")


def text(value):
    require(isinstance(value, str) and 0 < len(value) <= 240 and value == value.strip()
            and value.isprintable(), "Expected a short single line of text")
    return value


def ids(values):
    require(isinstance(values, list) and all(ID.fullmatch(text(v)) for v in values),
            "Expected a list of scenario IDs")
    return values


def project(repo, memory):
    root = Path(repo).resolve(strict=True)
    require(not Path(memory).resolve().is_relative_to(root), "Keep private decisions outside the project")
    return scope({"repo": root})


def notes(repo, memory, change=None):
    if memory is None:
        require(not change, "Supply a private memory path")
        return [], []
    name = project(repo, memory)
    if not change and not Path(memory).exists():
        return [], []
    with database(memory) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS product_notes (
            project TEXT, key TEXT, decision TEXT, body TEXT,
            PRIMARY KEY(project, key, decision))""")
        if change:
            key, decision, event = change
            require(ID.fullmatch(text(key)), "Invalid note key")
            if decision != "draft":
                db.execute("DELETE FROM product_notes WHERE project=? AND key=?", (name, key))
            if event:
                db.execute("INSERT OR REPLACE INTO product_notes VALUES(?,?,?,?)",
                           (name, key, decision, json.dumps(event)))
        confirmed, drafts = [], []
        for state, data in db.execute("SELECT decision, body FROM product_notes WHERE project=? ORDER BY key",
                                      (name,)):
            (confirmed if state == "confirmed" else drafts).append(json.loads(data))
    return confirmed, drafts


def record(repo, memory, event, *, confirmed=False):
    fields(event, "key kind source summary", "requirements reference applies_to")
    require(type(confirmed) is bool and event["kind"] in ("maintainer", "user", "preference")
            and event["source"] in ("user_relay", "user", "issue", "review", "observation"),
            "Invalid decision or provenance")
    text(event["summary"])
    if "reference" in event:
        text(event["reference"])
    if "applies_to" in event:
        require(ids(event["applies_to"]), "Select one or more target goals")
    require(not ids(event.get("requirements", [])) or event["kind"] != "preference",
            "Preferences are advisory")
    check_disclosure(event)
    notes(repo, memory, (event["key"], "confirmed" if confirmed else "draft", event))


def withdraw(repo, memory, key):
    notes(repo, memory, (key, "withdrawn", None))


def snapshot(repo, base):
    require(re.fullmatch("[0-9a-f]{40}", text(base)), "Use a full Git commit ID")

    def git(*args, data=None):
        return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=repo, input=data,
                                       env={**os.environ, "GIT_NO_LAZY_FETCH": "1"}, timeout=30,
                                       stderr=subprocess.PIPE)

    require(Path(os.fsdecode(git("rev-parse", "--show-toplevel").rstrip(b"\n"))).resolve() == repo
            and git("cat-file", "-t", base) == b"commit\n", "Expected checkout root and commit")
    blobs = {}
    size = 0
    for row in git("ls-tree", "-rlz", base).split(b"\0")[:-1]:
        meta, name = row.decode().split("\t", 1)
        mode, _, oid, length = meta.split()
        path = Path(name)
        if (not mode.startswith("100") or path.suffix not in SOURCE | DOCS or not name.isprintable()
                or re.search(r"(^|[./_-])(?:e2e|spec|smoke)([./_-]|$)", name)
                or name.endswith((".min.js", ".d.ts")) or PRIVATE.search(name) or tested_path(name)
                or EXCLUDED.intersection(path.parts)):
            continue
        size += int(length)
        require(size <= 64 * 1024**2 and len(blobs) < 10000, "Product snapshot too large")
        blobs[name] = oid
    contents = BytesIO(git("cat-file", "--batch", data="".join(o + "\n" for o in blobs.values()).encode()))
    for name, oid in blobs.items():
        obj, kind, length = contents.readline().split()
        require(obj.decode() == oid and kind == b"blob", "Missing source blob")
        raw = contents.read(int(length)).decode(errors="replace")
        require(contents.read(1) == b"\n", "Truncated source blob")
        if Path(name).suffix not in DOCS:
            raw = re.sub(r"(?m)^\s*import\s*\{[^}]*\}\s*from\s*[^\n]+",
                         lambda m: "\n" * m[0].count("\n"), raw)
            raw = "\n".join("" if s.lstrip().startswith(("//", "/*", "*", "#", "<!--")) else s
                            for s in raw.splitlines())
        yield name, raw


def discover(repo: Path, base: str, query: str) -> dict:
    """Start with a visible label. Follow an adjacent handler one hop into its module."""
    check_disclosure(text(query))
    locations, handlers, definitions, anchors = [], defaultdict(dict), defaultdict(list), set()
    for path, source in snapshot(repo.resolve(strict=True), base):
        doc = Path(path).suffix in DOCS
        for line, value in enumerate(source.splitlines(), 1):
            match = query.casefold() in value.casefold()
            if match:
                locations.append(dict(path=path, line=line, document=doc))
            if doc:
                continue
            for symbol in HANDLER.findall(value):
                handlers[path].setdefault(symbol, line)
                if match:
                    anchors.add(symbol)
            for symbol in DECLARED.findall(value):
                definitions[symbol].append((path, line))
    centers = defaultdict(list)
    for item in locations:
        if not item["document"]:
            centers[item["path"]].append(item["line"])
    for key in anchors:
        for path, line in definitions[key]:
            centers[path].append(line)

    def distance(numbers, line):
        ix = bisect_left(numbers, line)
        return min(abs(line - n) for n in numbers[max(0, ix - 1):ix + 1])

    # Prefer modules with both operations and state, then names matching the module.
    candidates = {}
    for path, numbers in centers.items():
        numbers.sort()
        nearby = sorted((distance(numbers, n), name, n) for name, n in handlers[path].items())
        if nearby:
            action = next((d for d, name, _ in nearby if not STATE.match(name)), 121)
            state = next((d for d, name, _ in nearby if STATE.match(name)), 121)
            stem = re.sub(r"[-_.]", "", Path(path).stem.lower())
            named = any(gap <= 120 and stem in name.lower() for gap, name, _ in nearby)
            candidates[path] = ((not named, action + state), nearby)
    locations.sort(key=lambda hit: (hit["document"], candidates.get(hit["path"], ((True, 1e6),))[0]))
    output = dict(status="advisory", base=base, query=query, locations=locations, actions=[], state=[])
    lines = [f"{query} · 静态线索，仅供定位，需核对实际行为。"]
    if not locations:
        lines.append("未定位到入口，可换同义词、菜单原文或语言重试。")
    lines.extend(f"{hit['path']}:{hit['line']}" for hit in locations[:8])
    for path in sorted(candidates, key=lambda p: candidates[p][0]):
        for gap, name, line in candidates[path][1]:
            if gap <= 120:
                group = "state" if STATE.match(name) else "actions"
                output[group].append(dict(name=name, path=path, line=line))
    for group, label in (("actions", "可能的操作"), ("state", "可能的读写")):
        shown = defaultdict(int)
        for item in output[group]:
            if shown[item["path"]] >= 6:
                continue
            lines.append(f"{label} · {item['name']} · {item['path']}:{item['line']}")
            shown[item["path"]] += 1
            if sum(shown.values()) == 12:
                break
    return dict(output, report="\n".join(lines))


def signals(goal):
    fields(goal, "id entry action state", "mode preserve")
    ids([goal["id"]])
    ids(goal.get("preserve", []))
    require(goal.get("mode", "new") in ("new", "extend"), "Invalid product change mode")
    seen = set()
    for facet in FACETS:
        terms = goal[facet]
        require(isinstance(terms, list) and 1 <= len(terms) <= 12, "Supply entry, action and state clues")
        for term in terms:
            term = text(term)
            require(term.lower() not in seen, "Provide independent clues")
            seen.add(term.lower())
            left = r"(?<![a-z0-9_$])" if term[0].isascii() and term[0].isalnum() else ""
            right = r"(?![a-z0-9_$])" if term[-1].isascii() and term[-1].isalnum() else ""
            yield facet, term, re.compile(left + re.escape(term) + right, re.I)


def inventory(repo, base, goals):
    patterns = {text(goal["id"]): list(signals(goal)) for goal in goals}
    require(len(patterns) == len(goals), "Duplicate goal ID")
    evidence, neighbors = [], {}
    for path, source in snapshot(repo, base):
        doc = Path(path).suffix in DOCS
        lower = source.lower()
        for goal, terms in patterns.items():
            for facet, term, pattern in terms:
                if term.lower() in lower and (hit := pattern.search(source)):
                    evidence.append(dict(goal=goal, facet=facet, term=hit[0], path=path,
                                         line=source.count("\n", 0, hit.start()) + 1, document=doc))
                    if not doc and path not in neighbors:
                        calls = {}
                        for m in HANDLER.finditer(source):
                            if m[0] not in calls:
                                calls[m[0]] = dict(name=m[0], path=path, line=source.count("\n", 0, m.start()) + 1)
                            if len(calls) == 20:
                                break
                        neighbors[path] = list(calls.values())
    return evidence, neighbors


def matching_paths(evidence, goal):
    by_path = defaultdict(lambda: defaultdict(set))
    for item in evidence:
        if item["goal"] == goal and not item["document"]:
            by_path[item["path"]][item["facet"]].add(item["term"].lower())
    actions = {sym for hits in by_path.values() if hits["entry"] for sym in hits["action"]}
    return sorted(path for path, hits in by_path.items() if hits["state"] and hits["action"] & actions)


def content_checks(spec, flag):
    if "scope" in spec:
        change = spec["scope"]
        fields(change, "agreed planned unit")
        for key in ("agreed", "planned"):
            number(change[key], 0, 10**8)
        unit = text(change["unit"])
        if change["planned"] > change["agreed"]:
            flag("scope", unit, f"从 {change['agreed']} 扩至 {change['planned']}，先试原范围并确认扩展。")
    content = spec.get("content", [])
    require(isinstance(content, list), "Expected item list")
    motifs = defaultdict(list)
    for item in content:
        fields(item, "id scope", "source source_scope locator motif")
        name = text(item["id"])
        require(item["scope"] in ("item", "album", "collection"), "Unknown claim scope")
        source, _, fragment = text(item["source"]).partition("#") if item.get("source") else ("", "", "")
        if not source or item.get("source_scope") != item["scope"] or not (
                fragment.strip() or item.get("locator") and text(item["locator"])):
            flag("source", name, "缺少同一范围的出处和段落定位，保留待核。")
        if item.get("motif"):
            motifs[text(item["motif"])].append(name)
    approved = set()
    if "batch" in spec:
        batch = spec["batch"]
        fields(batch, "count", "sample approved shared_motifs")
        number(batch["count"], 1, 10**8)
        if batch["count"] > 1 and (not batch.get("sample") or text(batch["sample"]) != batch.get("approved")):
            flag("sample", "batch", "先确认当前样图，再批量展开。")
        elif batch["count"] > 1:
            require(isinstance(batch.get("shared_motifs", []), list), "Expected confirmed motifs")
            approved = {text(m) for m in batch.get("shared_motifs", [])}
    for motif, names in motifs.items():
        if len(names) >= 3 and motif not in approved:
            flag("repetition", motif, "多幅画面共用构图，请比较样图或缩小批次。" + "、".join(names[:4]))


def applicable_notes(repo, memory, goals):
    confirmed, drafts = notes(repo, memory)
    selected = {goal["id"] for goal in goals}
    return [item for item in confirmed if "applies_to" not in item
            or selected.intersection(item["applies_to"])], drafts


def decisions(lessons):
    return [item for item in lessons if item["kind"] in ("maintainer", "user")]


def review(repo: Path, base: str, spec: dict, memory: Path | None = None) -> dict:
    fields(spec, "goals", "scope content batch")
    goals = spec["goals"]
    require(isinstance(goals, list) and 1 <= len(goals) <= 32 and all(isinstance(g, dict) and "id" in g
            for g in goals), "Expected a nonempty product brief")
    check_disclosure(spec)
    repo = repo.resolve(strict=True)
    evidence, neighbors = inventory(repo, base, goals)
    lessons, drafts = applicable_notes(repo, memory, goals)
    requirements, findings, related = [], [], []
    lines = [f"基线 {base[:12]}，静态线索仍需实机核对。"]

    def flag(kind, target, message):
        findings.append(dict(kind=kind, target=target, message=message))
        lines.append(f"{target} · {message}")

    for goal in goals:
        key = goal["id"]
        preserve = goal.get("preserve", [])
        requirements.extend([key, *preserve])
        paths = matching_paths(evidence, key)
        if paths and goal.get("mode", "new") == "new":
            flag("overlap", key, "原入口、操作与状态已有联系。优先复用原入口和状态，核对是否需要新增页面。")
        if goal.get("mode") == "extend" and (not paths or not set(preserve) - {key}):
            flag("compatibility", key, "请定位原行为，并为原用户保留独立的回归场景。")
        if not paths:
            lines.append(f"{key} · 未串起原入口、操作和状态，仍可能存在相似实现。")
        hits = [e for e in evidence if e["goal"] == key]
        for hit in sorted(hits, key=lambda e: e["path"] not in paths)[:8]:
            lines.append(f"{key} · {hit['term']} · {hit['path']}:{hit['line']}")
        for path in paths:
            for hit in neighbors[path]:
                if hit not in related:
                    related.append(hit)
                    if hit["name"] not in {e["term"] for e in hits}:
                        lines.append(f"一并核对 · {hit['name']} · {path}:{hit['line']}")
    for decision in decisions(lessons):
        requirements.extend(decision.get("requirements", []))
    for item in lessons:
        lines.append(f"{item['key']} · {item['source']} · {item['summary']}")
    content_checks(spec, flag)
    required = sorted(set(requirements))
    lines.append("待验收 " + "、".join(required))
    return dict(status="review_required" if findings else "passed", base=base, findings=findings,
                requirements=required, evidence=evidence, related=related, lessons=lessons, drafts=drafts,
                report="\n".join(lines))


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for cmd in ("discover", "review", "record", "withdraw"):
        p = commands.add_parser(cmd)
        p.add_argument("--repo", type=Path, required=True)
        if cmd != "discover":
            p.add_argument("--memory", type=Path, required=cmd != "review")
        if cmd in ("discover", "review"):
            p.add_argument("--base", required=True)
        if cmd == "discover":
            p.add_argument("--query", required=True)
        elif cmd == "review":
            p.add_argument("--spec", type=Path, required=True)
        elif cmd == "record":
            p.add_argument("--event", type=Path, required=True)
            p.add_argument("--confirmed", action="store_true")
        else:
            p.add_argument("--key", required=True)
    args = parser.parse_args()
    if args.command == "discover":
        print(json.dumps(discover(args.repo, args.base, args.query), ensure_ascii=False))
    elif args.command == "withdraw":
        withdraw(args.repo, args.memory, args.key)
    else:
        path = args.spec if args.command == "review" else args.event
        data = json.loads(path.read_bytes(), object_pairs_hook=unique_fields)
        if args.command == "record":
            record(args.repo, args.memory, data, confirmed=args.confirmed)
        else:
            result = review(args.repo, args.base, data, args.memory)
            print(json.dumps(result, ensure_ascii=False))
            return int(result["status"] != "passed")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f"Product review blocked: {exc}", file=sys.stderr)
        sys.exit(2)
