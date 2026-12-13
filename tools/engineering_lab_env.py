"""Discover a trusted CLI layout. Stage only approved text and hash-pinned offline packages."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from unicodedata import normalize
import zipfile

import arena_workspace as workspace
from benny_case import comparable_suite
from benny_project import git
import benny_sandbox

NODE = (".cjs", ".mjs", ".js")
ALLOWED = NODE + (".py", ".json", ".txt", ".toml", ".csv", ".md", ".html", ".css")
PRIVATE = re.compile(r"(?:^|[/_.-])(?:env|credentials?|tokens?|secrets?|keychain|passwords?|"
                     r"private[-_]?key|auth[-_]?token|api[-_]?key|node_modules)(?:[/_.-]|$)", re.I)
SENSITIVE = re.compile(r"-----BEGIN [^-\n]*PRIVATE KEY-----|\b(?:sk-|gh[pousr]_|github_pat_)[\w-]{16,}"
                       r"|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|\bBearer\s+[a-z0-9._~+/-]{16,}"
                       r"|://[^/\s:]+:[^/\s@]+@"
                       r"|(?:password|api[_-]?key|secret|token)['\"]?\s*[:=]\s*['\"][^'\"]{5,}"
                       r"|(?:/Users/|/home/|[A-Z]:\\Users\\)", re.I)


def require(check, reason):
    if not check:
        raise ValueError(reason)


def safe(path):
    return (isinstance(path, str) and len(path.encode()) < 240 and path.endswith(ALLOWED)
            and re.fullmatch(r"[\w][\w.-]*(/[\w][\w.-]*)*", path)
            and not PRIVATE.search(path))


def check_disclosure(data):
    require(not SENSITIVE.search(json.dumps(data, ensure_ascii=False).replace('\\"', '"')),
            "Potentially private material in selected text or diagnostics")


def tracked(repo, head):
    require(Path(git(repo, "rev-parse", "--show-toplevel").strip()).resolve() == repo,
            "Expected the Git checkout root")
    return set(git(repo, "ls-tree", "-r", "-z", "--name-only", head).split("\0")) - {""}


def tested_path(path):
    return bool(re.search(r"(^|/)(?:tests?/|test_|smoke[.]|test[.]|[^/]+[.](?:test|spec)[.])", path))


def node_script(package, name):
    value = package.get("scripts", {}).get(name)
    if value is None or name == "test" and value == "node --test":
        return None
    match = re.fullmatch(r"node\s+(?:\./)?([\w./-]+\.(?:js|cjs|mjs))", value)
    require(match, f"Provide a trusted {name} script path. npm shell scripts are not executed")
    return match[1]


def standalone_node_tests(files):
    """Only consider conventional test files that import Node's own assertions or runner."""
    core = re.compile(r"""(?:require\(\s*|from\s+|import\s+)['"](?:node:)?(?:assert(?:/strict)?|test)['"]""")
    return sorted(path for path, source in files.items()
                  if path.endswith(NODE) and tested_path(path)
                  and re.search(r"(^|/)(test_|test[.]|smoke[.])|[.](test|spec)[.]", path)
                  and core.search(source))


def detect(files, spec):
    paths = sorted(files)
    package = json.loads(files.get("package.json", "{}"))
    require(isinstance(package, dict), "Expected a package.json object")
    entry = spec.get("entry")
    if not entry:
        declared = package.get("bin") or package.get("main")
        if isinstance(declared, dict) and len(declared) == 1:
            declared = next(iter(declared.values()))
        names = [stem + ext for stem in ("cli", "main", "index", "app") for ext in NODE + (".py",)]
        if declared:
            require(isinstance(declared, str), "Ambiguous package entry. Set entry")
            entry = declared.removeprefix("./")
        else:
            entries = [base + name for base in ("", "src/") for name in names if base + name in files]
            if not entries:
                entries = [p for p in paths if p.endswith("/__main__.py")]
            require(len(entries) == 1, "Expected one CLI entry. Specify entry for this layout")
            entry = entries[0]
    require(entry in files and entry.endswith(NODE + (".py",)), "Missing approved CLI entry")
    python = entry.endswith(".py")
    suffixes = (".py",) if python else NODE
    build = spec.get("build")
    if not build and not python:
        build = node_script(package, "build")
    if not build:
        build = next((p for p in paths if p in {"build" + s for s in suffixes}), None)
    tests = spec.get("tests")
    skipped = []
    if tests is None:
        try:
            script = None if python else node_script(package, "test")
        except ValueError:
            tests = standalone_node_tests(files)
            if not tests:
                raise
            skipped = ["scripts." + key for key in ("pretest", "test", "posttest")
                       if key in package["scripts"]]
        else:
            tests = [script] if script else [p for p in paths if p.endswith(suffixes) and tested_path(p)
                                             and not p.endswith("/__init__.py")
                                             and re.search(r"(^|/)(test_|test[.]|smoke[.])|[.](test|spec)[.]", p)]
    require(isinstance(tests, list) and 1 <= len(tests) <= 24 and len(set(tests)) == len(tests)
            and all(p in files and p.endswith(suffixes) and p != entry for p in tests),
            "Expected approved independent tests")
    if build is not None:
        require(build in files and build.endswith(suffixes) and build not in [entry, *tests],
                "Build must name a separate trusted script")
    protected = set(tests + [build]).union(p for p in paths if tested_path(p))
    editable = spec.get("editable", [p for p in paths if p.endswith(suffixes) and p not in protected])
    create = spec.get("create", [])
    require(isinstance(editable, list) and isinstance(create, list) and (editable or create)
            and set(editable) <= set(files) and not set(editable + create) & protected
            and all(safe(p) and p.endswith(suffixes) and not tested_path(p) for p in editable + create)
            and len(set(editable + create)) == len(editable + create), "Invalid editable or create list")
    project = dict(driver="python" if python else "node", entry=entry, tests=tests, build=build,
                   editable=editable, create=create)
    if skipped:
        project.update(skipped_scripts=skipped, test_scope="independent_only")
    return project


def load(repo, head, spec, remote):
    tree = tracked(repo, head)
    if remote:
        require("files" in spec and "editable" in spec, "Model use requires explicit files and editable")
    paths = spec.get("files", sorted(p for p in tree if safe(p) and p.endswith(NODE + (".py", ".json"))))
    require(isinstance(paths, list) and 0 < len(paths) <= 512 and all(safe(p) for p in paths)
            and set(paths) <= tree, "Expected approved tracked regular project paths")
    create = spec.get("create", [])
    require(isinstance(create, list) and len(create) <= 16 and all(safe(p) for p in create),
            "Invalid new file path")
    combined = [normalize("NFC", p.casefold()) for p in paths + create]
    require(len(set(combined)) == len(combined), "Ambiguous project paths")
    for path in create:
        require(not (repo / path).exists() and not (repo / path).is_symlink() and path not in tree
                and not any(path.startswith(p + "/") or p.startswith(path + "/") for p in tree),
                "New path already exists or conflicts")
    require(not git(repo, "--no-optional-locks", "status", "--porcelain", "--", *paths),
            "Selected checkout files differ from HEAD")
    files = workspace.snapshot(repo, head, {"editable": paths, "support": []})
    if remote:
        check_disclosure(files)
    project = detect(files, spec)
    return project, files


def packages(items, project, files):
    """No setup hooks. Unpack approved pure wheel modules or npm text modules only."""
    require(isinstance(items, list) and len(items) <= 12, "Too many offline packages")
    libs, size = {}, 0

    def put(name, length, stream):
        nonlocal size
        size += length
        require(name not in libs and name not in files and name not in project["create"]
                and len(libs) < 1000 and 0 <= length <= 1_000_000 and size <= 8_000_000,
                "Package conflict or oversized dependency")
        data = stream.read(length + 1)
        require(len(data) == length and b"\0" not in data, "Expected bounded source text")
        libs[name] = data.decode()

    for item in items:
        require(isinstance(item, dict) and item.keys() == {"path", "sha256"}, "Expected path and sha256")
        path = Path(item["path"])
        require(path.is_absolute() and path.is_file() and not path.is_symlink()
                and 0 < path.stat().st_size <= 8_000_000, "Expected a local bounded archive")
        from io import BytesIO
        data = path.read_bytes()
        require(sha256(data).hexdigest() == item["sha256"], "Offline package digest mismatch")
        if project["driver"] == "python":
            require(path.name.endswith("-none-any.whl"), "Expected pure Python wheel")
            with zipfile.ZipFile(BytesIO(data)) as wheel:
                for entry in wheel.infolist():
                    if entry.is_dir() or ".dist-info/" in entry.filename:
                        continue
                    require(not stat.S_ISLNK(entry.external_attr >> 16) and safe(entry.filename)
                            and entry.filename.endswith((".py", ".json", ".txt")), "Unsupported wheel member")
                    with wheel.open(entry) as source:
                        put(entry.filename, entry.file_size, source)
        else:
            with tarfile.open(fileobj=BytesIO(data), mode="r:gz") as package:
                meta = package.getmember("package/package.json")
                require(meta.isreg() and meta.size <= 65536, "Missing package.json")
                name = json.load(package.extractfile(meta))["name"]
                require(re.fullmatch(r"[A-Za-z0-9][\w.-]*", name), "Only simple package names are supported")
                for entry in package:
                    if entry.isdir():
                        continue
                    require(entry.isreg() and entry.name.startswith("package/"), "Unexpected package member")
                    member = entry.name.removeprefix("package/")
                    if member in ("LICENSE", "NOTICE", "README"):
                        continue
                    require(safe(member) and member.endswith(NODE + (".json", ".md", ".txt")),
                            "Unsupported npm archive member")
                    put(f"node_modules/{name}/{member}", entry.size, package.extractfile(entry))
    return libs


def runtime(project):
    if project["driver"] == "python":
        version = sys.version.split()[0]
    else:
        node = node_binary()
        version = subprocess.check_output([node, "--version"], env={}, text=True, timeout=5).strip()
    return dict(driver=project["driver"], platform=sys.platform, version=version)


def node_binary():
    path = os.pathsep.join(p for p in os.get_exec_path() if Path(p).is_absolute())
    node = shutil.which("node", path=path)
    require(node, "Node unavailable on PATH")
    return Path(node).resolve()


# The source tree is read-only. The process can write only to its private scratch space.
def invoke(files, libs, project, mode, stdin="", target=None, *, args=()):
    with TemporaryDirectory(prefix="lab-") as tmp:
        root = Path(tmp).resolve()
        for name, data in {**libs, **files}.items():
            dest = root / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data.encode())
        if project["driver"] == "python":
            pre = "import runpy,sys;sys.path[:0]=['.','src'];"
            if mode == "syntax":
                pre += "import pathlib;[compile(pathlib.Path(p).read_bytes(),p,'exec') for p in sys.argv[1:]]"
                params = [p for p in files if p.endswith(".py")]
            elif mode == "unittest":
                pre += "import unittest;unittest.main(module=None)"
                params = [target]
            elif mode == "functions":
                pre += ("import unittest,inspect;"
                        "namespace=runpy.run_path(sys.argv.pop(1));"
                        "cases=[unittest.FunctionTestCase(f) for name,f in namespace.items() "
                        "if name.startswith('test_') and inspect.isfunction(f) and not inspect.iscoroutinefunction(f)];"
                        "result=unittest.TextTestRunner().run(unittest.TestSuite(cases));"
                        "sys.exit(not result.wasSuccessful() or not cases)")
                params = [target]
            elif target.endswith("/__main__.py"):
                pre += "runpy.run_module(sys.argv.pop(1),run_name='__main__')"
                params = [target.removeprefix("src/").removesuffix("/__main__.py").replace("/", ".")]
            else:
                pre += ("sys.path.insert(0,sys.argv[1].rpartition('/')[0] or '.');"
                        "runpy.run_path(sys.argv.pop(1),run_name='__main__')")
                params = [target]
            result = benny_sandbox._run(root, ["-ESB", "-X", "utf8", "-c", pre, *params, *args], stdin, 10)
        elif mode == "syntax":
            result = benny_sandbox._run(root, ["--check", target], "", 10, node=node_binary())
        else:
            result = benny_sandbox.run_node(root, [target, *args], stdin)
        for key in ("stdout", "stderr"):
            result[key] = result[key].replace(str(root) + "/", "")
        return result


def build(files, libs, project):
    targets = [None] if project["driver"] == "python" else [p for p in files if p.endswith(NODE)]
    for path in targets:
        checked = invoke(files, libs, project, "syntax", target=path)
        if checked["exit"]:
            return checked
    if project["build"]:
        return invoke(files, libs, project, "script", target=project["build"])
    return checked


def suite(files, libs, project):
    runs = {}
    for path in project["tests"]:
        mode = "script"
        if path.endswith(".py"):
            if re.search(r"(?m)^(?:import unittest|from unittest import )", files[path]):
                mode = "unittest"
            elif "__main__" not in files[path] and re.search(r"(?m)^(?:async )?def test_", files[path]):
                require(not re.search(r"(?m)^async def test_", files[path]), "Async test runner required")
                mode = "functions"
        result = comparable_suite(invoke(files, libs, project, mode, target=path))
        if mode == "unittest" and "Ran 0 tests in " in result["stderr"]:
            result["exit"] = 1
        runs[path] = result
    return runs
