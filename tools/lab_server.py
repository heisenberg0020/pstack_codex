"""Discover, stage and launch isolated local HTTP services for Lab checks."""
import ast
from contextlib import contextmanager
import json
from pathlib import Path
import re
import socket
import sys
from tempfile import TemporaryDirectory
import venv

from benny_project import digests
import benny_sandbox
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


def python_runner(tmp):
    """Create an empty venv without pip and bind it to the resolved interpreter."""
    venv.EnvBuilder(with_pip=False, symlinks=True).create(tmp / "venv")
    runner = tmp / "venv/bin/runner"
    runner.symlink_to(Path(sys.executable).resolve())
    return runner


def prepare(tmp, files, project, packages):
    src, scratch = tmp / "source", tmp / "scratch"
    scratch.mkdir()
    libs = env.packages(packages, {**project, "create": []}, files)
    for name, data in {**files, **libs}.items():
        path = src / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode())
    if project["driver"] == "python":
        python_runner(tmp)
        provided = {p.removeprefix("src/").split("/")[0].split(".")[0] for p in [*files, *libs]}
        missing = {m.split(".")[0] for m in project["imports"]} - sys.stdlib_module_names - provided
        require(not missing, "Missing offline Python imports: " + ", ".join(sorted(missing)))
    else:
        manifests = [json.loads(files["package.json"])] if "package.json" in files else []
        declared = {name for data in manifests for name in data.get("dependencies", {})}
        available = {name.split("/")[1] for name in libs}
        require(declared <= available, "Missing offline npm packages: " + ", ".join(sorted(declared - available)))
    return src, scratch, digests(libs)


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


@contextmanager
def service(project, src, scratch, log, *, dependencies=None, variables=None):
    """Run one service with only its declared local peers and scratch space."""
    with socket.socket() as sock:
        sock.bind((qa.HOST, 0))
        port = sock.getsockname()[1]
    argv = launcher(project, src, scratch, port)
    profile = argv.index("-p") + 1
    env_vars = dict(PORT=str(port), HOST=qa.HOST, HOME=str(scratch), TMPDIR=str(scratch), LC_ALL="C")
    for name, peer in (dependencies or {}).items():
        argv[profile] += f'\n(allow network-outbound (remote ip "localhost:{peer}"))\n'
        env_vars[name.upper() + "_URL"] = f"http://{qa.HOST}:{peer}"
    if project["driver"] == "node":
        # Node needs fstat on its stdout, never read access to evidence.
        argv[profile] += '(allow file-read-metadata (literal (param "LOG")))\n'
        argv[1:1] = ["-D", f"LOG={log}"]
    env_vars.update(variables or {})
    with qa.process(argv, src, env_vars, log) as child:
        yield child, port


class ServerNotReady(qa.Failed):
    """Readiness failed before any browser steps ran."""


def browse(project, files, packages, out, browser, receipt, *, expected_packages=None):
    receipt["browser"] = result = {}
    with TemporaryDirectory(prefix="http-lab-") as directory:
        tmp = Path(directory).resolve()
        src, scratch, libs = prepare(tmp, files, project, packages)
        if expected_packages is not None:
            require(libs == expected_packages, "Changed browser dependencies")
        receipt["packages"] = libs
        log = out / "server.log"
        with service(project, src, scratch, log) as (child, port):
            receipt["origin"] = origin = f"http://{qa.HOST}:{port}"
            try:
                qa.wait_ready(child, port, "/", 10, log)
            except qa.Failed as exc:
                raise ServerNotReady(str(exc)) from exc
            qa.run_browser(origin, browser, tmp, out, result, 60)
            require(child.poll() is None, "Server exited while browsing")
    return result
