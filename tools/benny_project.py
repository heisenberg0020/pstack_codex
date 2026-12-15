"""Immutable, operator-selected application map and bounded changes to its source."""
from difflib import unified_diff
from hashlib import sha256
from math import isfinite
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory


def git(repo, *args):
    return subprocess.check_output(["git", "--no-pager", "-C", repo, *args],
                                   stderr=subprocess.PIPE, timeout=15).decode("utf-8")


def validate_performance(policy):
    limits = {"min_baseline_ms", "max_after_ms", "min_speedup", "max_control_ratio"}
    if (not isinstance(policy, dict) or set(policy) != limits | {"samples"}
            or type(policy["samples"]) is not int or policy["samples"] not in (3, 5, 7, 9)
            or any(type(policy[key]) not in (float, int) or not 0 < policy[key] <= 10000
                   or not isfinite(policy[key]) for key in limits)
            or policy["min_speedup"] <= 1 or policy["max_control_ratio"] < 1):
        raise ValueError("Expected an odd sample count and bounded positive CLI performance thresholds")


def check_map(project, *, max_files=40):
    if not isinstance(project, dict):
        raise ValueError("Expected an application map")
    driver = project.get("driver", "python")
    fields = {"entry", "editable", "support", "tests", "repository"}
    if driver == "web":
        fields.add("observe")
    elif "performance" in project:
        validate_performance(project["performance"])
        fields.add("performance")
    if set(project) - {"driver"} != fields or driver not in ("python", "node", "web"):
        raise ValueError("Unknown driver or unexpected application map fields")
    for name in ("editable", "support", "tests"):
        if type(project[name]) is not list or not all(isinstance(v, str) for v in project[name]):
            raise ValueError("Expected string arrays in the CLI map")
    paths = project["editable"] + project["support"]
    tests = project["tests"]
    if (not isinstance(project["repository"], str)
            or not re.fullmatch(r"[\w.-]+/[\w.-]+", project["repository"])
            or not project["editable"] or len(set(paths)) != len(paths) or len(paths) > max_files
            or project["entry"] not in paths
            or not all(re.fullmatch(r"[\w][\w.-]*(/[\w][\w.-]*)*", path) for path in paths)
            or not tests):
        raise ValueError("Invalid project paths or missing tests")
    if driver == "web":
        from benny_browser import validate_web
        validate_web(project)
        return
    suffixes = (".py",) if driver == "python" else (".js", ".cjs", ".mjs")
    if (not project["entry"].endswith(suffixes)
            or not all(name.endswith(suffixes) for name in project["editable"])
            or not ((driver == "python" and tests[:2] == ["-m", "unittest"])
                    or (tests[0] in project["support"] and tests[0].endswith(suffixes)))):
        raise ValueError("Invalid CLI entry, writable paths or smoke tests")


def snapshot(repo, commit, project):
    if not re.fullmatch(r"[0-9a-f]{40}", commit) or git(repo, "rev-parse", commit+"^{commit}").strip() != commit:
        raise ValueError("Use a full, local, trusted Git commit")
    files = {}
    for path in project["editable"] + project["support"]:
        meta = git(repo, "ls-tree", "-l", commit, "--", path)
        if not meta.startswith(("100644 blob ", "100755 blob ")) or int(meta.split()[3]) > 65536:
            raise ValueError("Map must name small regular files at this commit: " + path)
        files[path] = git(repo, "show", f"{commit}:{path}")
    if sum(len(v.encode()) for v in files.values()) > 100000:
        raise ValueError("Narrow the project map to at most 100KB")
    return files


def run(files, argv, stdin, driver):
    from benny_sandbox import run_python, run_node
    with TemporaryDirectory(prefix="benny-target-") as temp:
        root = Path(temp).resolve()
        for path, text in files.items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_bytes(text.encode())
        runner = run_node if driver == "node" else run_python
        result = runner(root, argv, stdin)
        for key in ("stdout", "stderr"):
            result[key] = result[key].replace(str(root) + "/", "")
        return result


def exercise(files, project, plan, media=None):
    driver = project.get("driver", "python")
    if driver == "web":
        from benny_browser import exercise_web
        return exercise_web(files, project, plan, media)
    cli = [project["entry"]]
    return {"symptom": [run(files, cli, plan["stdin"], driver) for _ in range(2)],
            "control": run(files, cli, plan["control_stdin"], driver),
            "suite": run(files, project["tests"], "", driver)}


def change(files, edits, editable):
    updated = files.copy()
    for edit in edits:
        path, old, new = edit["path"], edit["old"], edit["new"]
        if (path not in editable or not old.strip() or old == new
                or updated[path].count(old) != 1 or "\r" in new):
            raise ValueError("Out-of-scope or ambiguous edit")
        updated[path] = updated[path].replace(old, new, 1)
    return updated


def render_patch(files, updated, editable):
    """Render a bounded, canonical diff without applying it."""
    parts = []
    for path in editable:
        if files[path] == updated[path]:
            continue
        if not updated[path].strip():
            raise ValueError("Refusing empty replacement")
        for line in unified_diff(files[path].splitlines(True), updated[path].splitlines(True),
                                 "a/" + path, "b/" + path):
            parts.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    patch = "".join(parts)
    if not patch or len(patch.encode()) > 16000 or len(parts) > 150:
        raise ValueError("Empty or oversized patch")
    return patch


def make_patch(files, updated, editable):
    patch = render_patch(files, updated, editable)
    if replay_patch(files, patch) != updated:
        raise ValueError("Patch does not reproduce the tested sources")
    return patch


def replay_patch(files, patch, *, expected_paths=None):
    """Require exactly the original paths, plus any caller-approved creations."""
    expected = files.keys() if expected_paths is None else dict.fromkeys(expected_paths).keys()
    if not files.keys() <= expected:
        raise ValueError("Refusing missing files")
    with TemporaryDirectory(prefix="benny-apply-") as temp:
        root = Path(temp)
        for path, text in files.items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_bytes(text.encode())
        subprocess.run(["git", "apply", "--no-index", "--whitespace=error", "-"],
                       cwd=root, input=patch.encode(), capture_output=True, check=True, timeout=10)
        if any(p.is_symlink() for p in root.rglob("*")):
            raise ValueError("Refusing symlinks")
        if {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()} != expected:
            raise ValueError("Refusing new or missing files")
        return {path: (root / path).read_bytes().decode() for path in expected}


def digests(files):
    return {k: sha256(v.encode()).hexdigest() for k, v in files.items()}
