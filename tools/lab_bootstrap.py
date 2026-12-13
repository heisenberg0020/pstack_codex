"""Discover a trusted local HTTP application and exercise it in a temporary environment."""
import argparse
import ast
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import venv

sys.path.insert(0, str(Path(__file__).resolve().parent))
from arena_workspace import snapshot
import benny_sandbox
import engineering_lab as lab
import engineering_lab_env as env
from engineering_lab_env import require
import project_qa as qa


def dependencies(name, text):
    if name.endswith(".py"):
        tree = ast.parse(text)
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and not node.level:
                names.add(node.module)
            elif isinstance(node, ast.Import):
                names.update(item.name for item in node.names)
        return names
    return set(re.findall(r"""(?:require\(\s*|from\s+|import\s+)['"]([^'"]+)['"]""", text))


def discover(files):
    found = []
    for name, text in files.items():
        if (env.tested_path(name) or not name.endswith((".py", *env.NODE))
                or not re.search(r"\bPORT\b", text)):
            continue
        deps = dependencies(name, text)
        if name.endswith(".py"):
            if "http.server" in deps or ("http" in deps and "HTTPServer" in text):
                found.append(dict(driver="python", entry=name, imports=sorted(deps)))
        elif {"http", "node:http"} & deps and "listen" in text:
            found.append(dict(driver="node", entry=name, imports=sorted(deps)))
    require(len(found) == 1, "Expected exactly one PORT-based http.server or Node http entry")
    return found[0]


def checkout(repo, commit):
    names = sorted(p for p in env.tracked(repo, commit) if env.safe(p))
    require(0 < len(names) <= 512, "Expected a small text project")
    files = snapshot(repo, commit, {"editable": names, "support": []})
    env.check_disclosure(files)
    return files


def patched(repo, spec, result, original, commit):
    # Regenerate and test the proposal before allowing any additional server execution.
    replay = lab.run(lab.options(["--repo", str(repo), "--input", str(spec), "--replay", str(result)]))
    require(replay["commit"] == commit and replay["status"] == "replay_passed", "Proposal changed")
    patch = (result / "candidate.patch").read_bytes()
    require(sha256(patch).hexdigest() == replay["patch_sha256"], "Candidate differs from replay")
    updated = dict(original)
    with TemporaryDirectory() as directory:
        root = Path(directory)
        for name in replay["updated"]:
            require(env.safe(name), "Unsafe proposal path")
            if name in original:
                dest = root / name
                dest.parent.mkdir(exist_ok=True, parents=True)
                dest.write_bytes(original[name].encode())
        subprocess.run(["git", "apply", "--no-index", "--whitespace=error", "-"], cwd=root,
                       input=patch, check=True, timeout=10, capture_output=True)
        for name, digest in replay["updated"].items():
            data = (root / name).read_bytes()
            require(sha256(data).hexdigest() == digest, "Patch application differs from lab")
            updated[name] = data.decode()
    return updated, replay["patch_sha256"]


def prepare(tmp, files, project, packages):
    src, scratch = tmp / "source", tmp / "scratch"
    scratch.mkdir()
    libs = env.packages(packages, {**project, "create": []}, files)
    for name, data in {**files, **libs}.items():
        path = src / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode())
    if project["driver"] == "python":
        # No pip, site customizations or user installations.
        venv.EnvBuilder(with_pip=False, symlinks=True).create(tmp / "venv")
        # Avoid following user-level symlink chains in the sandbox.
        (tmp / "venv/bin/runner").symlink_to(Path(sys.executable).resolve())
        provided = {p.removeprefix("src/").split("/")[0].split(".")[0] for p in [*files, *libs]}
        missing = {m.split(".")[0] for m in project["imports"]} - sys.stdlib_module_names - provided
        require(not missing, "Missing offline Python imports: " + ", ".join(sorted(missing)))
    else:
        manifests = [json.loads(files["package.json"])] if "package.json" in files else []
        declared = {name for data in manifests for name in data.get("dependencies", {})}
        available = {name.split("/")[1] for name in libs}
        require(declared <= available, "Missing offline npm packages: " + ", ".join(sorted(declared - available)))
    return src, scratch, lab.digests(libs)


def launcher(project, src, scratch, port):
    require(sys.platform == "darwin", "Browser app isolation currently requires macOS sandbox-exec")
    node = env.node_binary() if project["driver"] == "node" else None
    python = Path(sys.executable).resolve()
    command = benny_sandbox._command(src, scratch, python, node)
    # Extend the read-only CLI sandbox with just this run's listening port.
    command[-2] += f'\n(allow network-bind network-inbound (local ip "localhost:{port}"))\n'
    if node:
        return [*command, "-IBS", "-c", benny_sandbox._BOOTSTRAP, "1048576", "60", node, "--", project["entry"]]
    venv_dir = src.parent / "venv"
    command[-2] += '(allow file-read* (subpath (param "VENV")))\n'
    command[1:1] = ["-D", f"VENV={venv_dir}"]
    start = ("import runpy,sys;assert sys.prefix!=sys.base_prefix;"
             "sys.path[:0]=[sys.argv[1].rpartition('/')[0] or '.', '.', 'src'];"
             "runpy.run_path(sys.argv.pop(1),run_name='__main__')")
    return [*command, "-IBS", "-c", benny_sandbox._BOOTSTRAP, "1048576", "60",
            venv_dir / "bin/runner", "-IB", "-c", start, project["entry"]]


def observation(browser, expected):
    pages = {v["path"]: v["visible_text"] for v in browser["visits"] if "button" not in v}
    matches = []
    for v in browser["visits"]:
        if "button" not in v or v["path"] not in pages:
            continue
        before, after = pages[v["path"]], v["visible_text"]
        if (before != after if not expected else expected not in before and expected in after):
            matches.append(dict(path=v["path"], button=v["button"]["text"]))
    return matches


def exercise(project, files, packages, out, expected, receipt):
    out.mkdir(mode=0o700)
    browser = dict(path="/", explore=dict(limit=8, depth=2, buttons=True, capture_text=True))
    receipt["browser"] = result = {}
    with TemporaryDirectory(prefix="http-lab-") as directory:
        tmp = Path(directory).resolve()
        src, scratch, libs = prepare(tmp, files, project, packages)
        receipt["packages"] = libs
        with socket.socket() as sock:
            sock.bind((qa.HOST, 0))
            port = sock.getsockname()[1]
        origin = f"http://{qa.HOST}:{port}"
        receipt["origin"] = origin
        argv = launcher(project, src, scratch, port)
        server_env = dict(PORT=str(port), HOST=qa.HOST, HOME=str(scratch), TMPDIR=str(scratch), LC_ALL="C")
        log = out / "server.log"
        if project["driver"] == "node":
            # Node checks descriptor metadata during initialization. Only expose
            # fstat for the server's own stdout, never read access to evidence.
            argv[argv.index("-p")+1] += '(allow file-read-metadata (literal (param "LOG")))\n'
            argv[1:1] = ["-D", f"LOG={log}"]
        with qa.process(argv, src, server_env, log) as child:
            qa.wait_ready(child, port, "/", 10, log)
            qa.run_browser(origin, browser, tmp, out, result, 60)
            require(child.poll() is None, "Server exited while browsing")
        receipt["matches"] = observation(result, expected)
        receipt["passed"] = bool(receipt["matches"])


def run(args, report):
    repo = args.repo.resolve(strict=True)
    commit = lab.git(repo, "rev-parse", "HEAD").strip()
    report["commit"] = commit
    require(not lab.git(repo, "--no-optional-locks", "status", "--porcelain", "--untracked-files=no"),
            "Commit tracked changes first")
    original = checkout(repo, commit)
    report["project"] = project = discover(original)
    report["runtime"] = env.runtime(project)
    report["expected"] = args.expect
    packages = lab.spec_from(args.input).get("packages", []) if args.input else []
    current = original
    if args.lab:
        require(args.input, "A lab proposal requires its original --input")
        current, report["patch_sha256"] = patched(repo, args.input, args.lab, original, commit)
        require(discover(current)["entry"] == project["entry"], "Server entry changed")
        report["before"] = {}
        exercise(project, original, packages, args.out / "before", args.expect, report["before"])
    report["after"] = {}
    exercise(discover(current), current, packages, args.out / "after", args.expect, report["after"])
    require(lab.git(repo, "rev-parse", "HEAD").strip() == commit, "Checkout moved")
    if not report["after"]["passed"]:
        raise qa.Failed("No explored button revealed the expected new visible text")
    if args.lab:
        report["transition"] = "green_to_green" if report["before"]["passed"] else "red_to_green"
    report["status"] = "passed"


def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--expect", default="")
    parser.add_argument("--lab", type=Path)
    parser.add_argument("--input", type=Path)
    args = parser.parse_args(argv)
    args.out = args.out.resolve()
    if args.out.is_relative_to(args.repo.resolve()) or args.out.exists():
        parser.error("Use a new evidence directory outside the project")
    args.out.mkdir(parents=True, mode=0o700)
    report = {}
    try:
        run(args, report)
    except qa.Failed as exc:
        report.update(status="failed", error=str(exc))
    except (RuntimeError, SyntaxError, ValueError, OSError, TypeError, KeyError, subprocess.SubprocessError,
            lab.tarfile.TarError, lab.zipfile.BadZipFile) as exc:
        report.update(status="blocked", error=str(exc))
    lab.write(args.out / "report.json", report)
    print(json.dumps(report, ensure_ascii=False))
    return {"passed": 0, "failed": 1, "blocked": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
