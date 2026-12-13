"""Select bounded, literal Git blobs and disclose only requested source windows."""
from io import BytesIO
from itertools import batched, islice
import os
import re
import subprocess
from unicodedata import normalize

from benny_project import check_map as check_benny_map

MAX_FILES = 512
MAX_BLOB = 1024 * 1024
MAX_TREE = 8 * MAX_BLOB
MAX_READ = 100_000


def check_map(project):
    if not isinstance(project, dict):
        raise ValueError("Expected an application map")
    base = project.copy()
    editable, support, tests = (base[key] for key in ("editable", "support", "tests"))
    if not all(isinstance(group, list) and all(isinstance(p, str) for p in group)
               for group in (editable, support, tests)) or not editable:
        raise ValueError("Expected arrays of mapped paths and tests")
    paths = editable + support
    names = {normalize("NFC", p.casefold()) for p in paths}
    if len(names) != len(paths) or len(paths) > MAX_FILES or any(len(p.encode()) > 256 for p in paths):
        raise ValueError("Oversize map or ambiguous file names")
    if "build" in base:
        build = base.pop("build")
        if (not isinstance(build, list) or len(build) != 1 or build[0] not in support
                or not build[0].endswith((".py", ".js", ".mjs", ".cjs"))
                or build[0] == base["entry"] or build[0] in tests):
            raise ValueError("Build must name one separate read-only Python or Node script")
    # Keep Benny's path, driver and test rules. Include each required reference
    # in every batch without widening the limit for Benny's other callers.
    core = {base["entry"], editable[0], *tests[:5]}
    for group in batched(paths, 32):
        selected = core.union(group)
        check_benny_map({**base, "editable": [p for p in editable if p in selected],
                         "support": [p for p in support if p in selected]})


def snapshot(repo, commit, project):
    """Read the approved objects in two Git calls, never following links or lazy-fetching."""
    def git(*args, data=None):
        return subprocess.check_output(
            ["git", "--no-pager", "--literal-pathspecs", "-C", repo, *args],
            input=data, stderr=subprocess.PIPE, timeout=15,
            env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "",
                 "GIT_NO_REPLACE_OBJECTS": "1"})

    if not isinstance(commit, str) or not re.fullmatch("[0-9a-f]{40}", commit):
        raise ValueError("Use a full local Git commit")
    paths = project["editable"] + project["support"]
    metadata = git("ls-tree", "-l", "-z", commit + "^{commit}", "--", *paths)
    blobs = {}
    for entry in metadata.split(b"\0"):
        if not entry:
            continue
        meta, path = entry.split(b"\t", 1)
        mode, kind, oid, size = meta.split()
        if mode not in (b"100644", b"100755") or kind != b"blob" or int(size) > MAX_BLOB:
            raise ValueError("Expected a bounded regular Git blob")
        blobs[path.decode()] = (oid, int(size))
    if set(blobs) != set(paths) or sum(n for _, n in blobs.values()) > MAX_TREE:
        raise ValueError("Missing file or oversized application map")
    stream = BytesIO(git("cat-file", "--batch", data=b"".join(oid + b"\n" for oid, _ in blobs.values())))
    files = {}
    for path, (oid, size) in blobs.items():
        if stream.readline().split() != [oid, b"blob", str(size).encode()]:
            raise ValueError("Git object changed")
        data = stream.read(size)
        if b"\0" in data or stream.read(1) != b"\n":
            raise ValueError("Expected UTF-8 text files")
        files[path] = data.decode()
    return files


def search(files, query):
    if not isinstance(query, str) or not query.strip() or len(query) > 128 or query.splitlines() != [query]:
        raise ValueError("Expected a short literal query")
    matches = []
    for path, source in files.items():
        for line, text in enumerate(source.splitlines(), 1):
            hit = text.find(query)
            if hit >= 0:
                if len(matches) == 20:
                    return {"query": query, "matches": matches, "truncated": True}
                matches.append({"path": path, "line": line, "text": text[max(0, hit-80):hit+208]})
    return {"query": query, "matches": matches, "truncated": False}


def sources(files, windows):
    selected = {}
    for path, window in windows.items():
        text = files[path]
        if window:
            start, end = window
            text = "".join(islice(text.splitlines(True), start - 1, end))
        selected[path] = text
    return selected


def select(files, windows, request):
    """Keep the latest view of a file. Evict older views when the input budget is full."""
    def fits(views):
        return sum(len(text.encode()) for text in sources(files, views).values()) <= MAX_READ

    if not fits(request):
        return {"status": "read_too_large", "detail": "Use smaller read_lines ranges (100000 bytes total)."}
    if not fits({**windows, **request}):
        windows.clear()
    windows.update(request)
    return {"status": "read", "paths": list(request), "ranges": request}
