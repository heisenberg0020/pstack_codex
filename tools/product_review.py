"""Trace a proposed change through a committed product and recall local decisions."""
import argparse
from collections import defaultdict
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from source_policy import check_disclosure, PRIVATE, require, tested_path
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
DECLARED = re.compile(r"\b(?:function|def|fn|func|fun)\s+([a-zA-Z_]\w*)\s*\("
                      r"|\b(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s+)?(?:\([^()\n]*\)|\w+)\s*=>")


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


def scopes(path, source):
    """Separate handler bodies from module code. Retain original line numbers."""
    module = source.splitlines()
    functions = []
    for i, line in enumerate(module):
        declarations = list(DECLARED.finditer(line))
        if not declarations:
            continue
        # Handle adjacent single-line declarations without rescanning every prefix.
        if len(declarations) > 1:
            starts = [m.start() for m in declarations] + [len(line)]
            parts = [line[a:b] for a, b in zip(starts, starts[1:])]
            if all(part.count("{") == part.count("}") for part in parts):
                functions.extend((m[1] or m[2], i+1, part) for m, part in zip(declarations, parts))
                module[i] = line[:starts[0]]
                continue
        match = declarations[0]
        name = match[1] or match[2]
        last = i
        if path.endswith(".py"):
            indent = len(line) - len(line.lstrip())
            while last+1 < len(module):
                nxt = module[last+1]
                if nxt.strip() and len(nxt) - len(nxt.lstrip()) <= indent:
                    break
                last += 1
        else:
            # Parameter types can themselves contain braces in a TypeScript signature.
            params = line.count("(") - line.count(")")
            while params > 0 and last+1 < len(module):
                last += 1
                params += module[last].count("(") - module[last].count(")")
            depth = module[last].count("{") - module[last].count("}")
            while depth > 0 and last+1 < len(module):
                last += 1
                depth += module[last].count("{") - module[last].count("}")
        functions.append((name, i+1, "\n".join(module[i:last+1])))
        module[i:last+1] = [""] * (last-i+1)
    yield "", 1, "\n".join(module)
    yield from functions


def trace(files, entry, action):
    """Follow the binding at the entry, without pooling unrelated handler bodies."""
    definitions = defaultdict(list)
    anchors, pages = [], {}
    for path, source in files.items():
        if Path(path).suffix in DOCS:
            continue
        for name, line, body in scopes(path, source):
            block = (path, line, body)
            if name:
                definitions[name].append(block)
            elif path.endswith(".html"):
                pages[path] = body
            if entry.search(body):
                anchors.append((name, block))
    for owner, block in anchors:
        path, line, body = block
        if owner:
            if len(definitions[owner]) != 1:
                continue
            if action.fullmatch(owner) or any(m[0] not in definitions for m in action.finditer(body)):
                yield block
            # HTML state also lives in the document that bound the event handler.
            if path in pages and action.fullmatch(owner) and re.search(
                    rf"""on\w+\s*=\s*["'][^"']*\b{re.escape(owner)}\s*\(""", pages[path], re.I):
                yield path, 1, pages[path]
        # A module can contain many unrelated menu rows. Only follow the matching row.
        rows = body.splitlines()
        for pos, row in enumerate(rows, line):
            if not entry.search(row):
                continue
            for hit in action.finditer(row):
                targets = definitions.get(hit[0], [])
                if len(targets) == 1:
                    yield targets[0]
                elif not targets and not owner:
                    yield path, pos, row
        if not owner and path.endswith(".py"):
            # CLI modules can expose a screen label beside its single entry function.
            if action.search(body):
                yield block
            for symbol, targets in definitions.items():
                if len(targets) == 1 and targets[0][0] == path and action.fullmatch(symbol):
                    start = targets[0][1] - 1
                    if entry.search("\n".join(rows[max(0, start-4):start])):
                        yield targets[0]


def nearby(path, start, body):
    hits = {}
    for m in HANDLER.finditer(body):
        if m[0] not in hits:
            hits[m[0]] = dict(name=m[0], path=path, line=start+body.count("\n", 0, m.start()))
        if len(hits) >= 20:
            break
    return list(hits.values())


def discover(repo: Path, base: str, query: str) -> dict:
    check_disclosure(text(query))
    files = dict(snapshot(repo.resolve(strict=True), base))
    entry = re.compile(re.escape(query), re.I)
    locations = [dict(path=p, line=i, document=Path(p).suffix in DOCS)
                 for p, src in files.items() for i, line in enumerate(src.splitlines(), 1) if entry.search(line)]
    blocks = dict.fromkeys(trace(files, entry, HANDLER))
    traced = {path for path, _, _ in blocks}
    locations.sort(key=lambda hit: (hit["document"], hit["path"] not in traced))
    output = dict(status="advisory", base=base, query=query, locations=locations, actions=[], state=[])
    lines = [f"{query} · 静态线索，仅供定位，需核对实际行为。"]
    if not locations:
        lines.append("未定位到入口，可换同义词、菜单原文或语言重试。")
    lines.extend(f"{hit['path']}:{hit['line']}" for hit in locations[:8])
    for block in blocks:
        for hit in nearby(*block):
            group = "state" if STATE.match(hit["name"]) else "actions"
            output[group].append(hit)
    for group, label in (("actions", "可能的操作"), ("state", "可能的读写")):
        for item in output[group][:12]:
            lines.append(f"{label} · {item['name']} · {item['path']}:{item['line']}")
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
    files = dict(snapshot(repo, base))
    evidence, related = [], {}
    for goal in goals:
        key = text(goal["id"])
        require(key not in related, "Duplicate goal ID")
        terms = list(signals(goal))
        patterns = {facet: re.compile("|".join(p.pattern for f, _, p in terms if f == facet), re.I)
                    for facet in FACETS}
        relevant = {p: src for p, src in files.items()
                    if patterns["entry"].search(src) or patterns["action"].search(src)}
        for path, source in files.items():
            lower = source.lower()
            for facet, term, pattern in terms:
                if term.lower() in lower and (hit := pattern.search(source)):
                    evidence.append(dict(goal=key, facet=facet, term=hit[0], path=path,
                                         line=source.count("\n", 0, hit.start())+1, document=Path(path).suffix in DOCS))
        related[key] = {}
        for path, start, body in trace(relevant, patterns["entry"], patterns["action"]):
            if patterns["state"].search(body):
                related[key].setdefault(path, []).extend(nearby(path, start, body))
    return evidence, related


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
        paths = neighbors[key]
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
            for hit in paths[path]:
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
