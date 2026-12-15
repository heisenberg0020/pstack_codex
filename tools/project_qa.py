"""Run an operator-reviewed QA map against a trusted local Git commit (POSIX)."""
import argparse
from contextlib import contextmanager, ExitStack
from hashlib import file_digest, sha256
from http.client import HTTPConnection, HTTPException
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from time import monotonic, sleep

HOST = "127.0.0.1"
DRIVER = Path(__file__).resolve().with_suffix(".cjs")


class Failed(Exception):
    """The project ran but did not meet the requested checks."""


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate map fields")
    return obj


def fields(obj, required, optional=""):
    if not isinstance(obj, dict) or not set(required.split()) <= obj.keys() or (
        obj.keys() - set((required + " " + optional).split())
    ):
        raise ValueError(f"Expected fields [{required}], optional [{optional}]")


def local_path(path):
    if not isinstance(path, str) or not re.fullmatch(r"/(?!/)[!-~]*", path) or "\\" in path or "#" in path:
        raise ValueError("Use a local HTTP path starting with a single /")


def number(value, low, high, kind=int):
    if type(value) not in (kind, int) or not low <= value <= high:
        raise ValueError(f"Expected a number between {low} and {high}")


def validate(plan):
    fields(plan, "", "cwd node_modules commands timeout_s server http browser sqlite env")
    cwd = Path(plan.get("cwd", "."))
    if cwd.is_absolute() or ".." in cwd.parts or not isinstance(plan.get("node_modules", False), bool):
        raise ValueError("Use a relative cwd and boolean node_modules")
    number(plan.get("timeout_s", 120), 1, 1800)
    env = plan.get("env", {})
    if not isinstance(env, dict) or not all(isinstance(v, str) for v in env.values()):
        raise ValueError("env must map variable names to strings")
    commands = plan.get("commands", [])
    probes = plan.get("http", [])
    if not isinstance(commands, list) or not isinstance(probes, list):
        raise ValueError("commands and http must be lists")
    if ("server" in plan) != bool(probes or "browser" in plan) or not (commands or "server" in plan):
        raise ValueError("Provide commands or a server with HTTP or browser checks")
    extra = []
    if "server" in plan:
        server = plan["server"]
        fields(server, "argv ready")
        local_path(server["ready"])
        extra.append(server["argv"])
    for cmd in commands + extra:
        if not isinstance(cmd, list) or not cmd or not cmd[0] or not all(isinstance(v, str) for v in cmd):
            raise ValueError("Commands must be nonempty argv arrays")
    for probe in probes:
        fields(probe, "path", "status contains samples p95_ms method json")
        local_path(probe["path"])
        number(probe.get("status", 200), 100, 599)
        method = probe.get("method", "GET")
        if method not in ("GET", "POST", "PUT", "PATCH", "DELETE") or (
            method == "GET" and "json" in probe
        ) or not isinstance(probe.get("contains", ""), str):
            raise ValueError("Invalid HTTP check")
        number(probe.get("samples", 1), 1, 100 if method == "GET" else 1)
        if "p95_ms" in probe:
            number(probe["p95_ms"], 0, 60000, float)
    if "browser" in plan:
        browser = plan["browser"]
        fields(browser, "path", "steps max_ms explore")
        local_path(browser["path"])
        if "max_ms" in browser:
            number(browser["max_ms"], 0, 300000, float)
        if "explore" in browser:
            explore = browser["explore"]
            fields(explore, "limit depth", "buttons error_text capture_text")
            number(explore["limit"], 1, 30)
            number(explore["depth"], 0, 5)
            if any(type(explore.get(k, False)) is not bool for k in ("buttons", "capture_text")):
                raise ValueError("Expected boolean exploration flags")
            if "error_text" in explore and (not isinstance(explore["error_text"], str)
                                             or not 1 <= len(explore["error_text"].strip()) <= 120):
                raise ValueError("Expected short visible error indicator")
        steps = browser.get("steps", [])
        if not isinstance(steps, list) or not steps and "explore" not in browser:
            raise ValueError("Expected browser steps")
        for step in steps:
            if not isinstance(step, dict) or step.get("op") not in ("click", "fill", "text"):
                raise ValueError("Expected click, fill or text")
            fields(step, "op selector" if step["op"] == "click" else "op selector value")
            if not all(isinstance(v, str) for v in step.values()) or not step["selector"].strip():
                raise ValueError("Expected CSS selector and string values")
        if steps and steps[-1]["op"] != "text":
            raise ValueError("End browser checks with a visible text assertion")
    if "sqlite" in plan:
        fields(plan["sqlite"], "query rows")
        if (not isinstance(plan["sqlite"]["query"], str) or not isinstance(plan["sqlite"]["rows"], list)
                or not re.match(r"\s*SELECT\b", plan["sqlite"]["query"], re.I)):
            raise ValueError("Expected a SQL query and result rows")


def digest(path):
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def tree(root, links=False):
    """Bind files, executable bits and internal dependency links; never follow a fixture link."""
    result = sha256()
    for file in sorted(root.rglob("*")):
        if file.is_symlink():
            if not links or file.readlink().is_absolute() or not file.resolve().is_relative_to(root):
                raise ValueError(f"External or unsupported link: {file.name}")
            content = "link:" + str(file.readlink())
        elif file.is_dir():
            continue
        else:
            if not file.is_file():
                raise ValueError("Only regular files supported")
            content = digest(file)
        key = [file.relative_to(root).as_posix(), file.lstat().st_mode & 0o111, content]
        result.update(json.dumps(key).encode())
    return result.hexdigest()


def manifests(folder):
    hashes = {}
    for name in ("package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock"):
        path = folder / name
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError("Expected regular dependency manifests")
        if path.is_file():
            hashes[name] = digest(path)
    return hashes


def copy_dependencies(checkout, cwd, *, pinned=True):
    """Paired builds must match the checkout, including after a candidate patch."""
    if pinned and manifests(checkout) != manifests(cwd):
        raise ValueError("Preinstalled dependencies require the same manifest and lock")
    deps = checkout / "node_modules"
    if not deps.is_dir() or deps.resolve() != deps:
        raise ValueError("Expected preinstalled node_modules under the trusted checkout")
    copied = shutil.copytree(deps, cwd / "node_modules", symlinks=True)
    return tree(copied, links=True)


def snapshot(repo, requested, plan, tmp, report, artifact=None):
    env = dict(PATH=os.environ["PATH"], GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1",
               GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0")

    def git(*args, stdout=subprocess.PIPE):
        result = subprocess.run(["git", *args], cwd=repo, env=env, stdin=subprocess.DEVNULL,
                                stdout=stdout, stderr=subprocess.PIPE, timeout=60)
        if result.returncode:
            raise ValueError(result.stderr.decode(errors="replace")[:500])
        return result.stdout

    if Path(os.fsdecode(git("rev-parse", "--show-toplevel").rstrip())).resolve() != repo:
        raise ValueError("--repo must name the Git checkout root")
    if requested is not None and not re.fullmatch("[a-f0-9]{40}", requested):
        raise ValueError("Use a full commit SHA")
    commit = git("rev-parse", "--verify", (requested or "HEAD") + "^{commit}").decode().strip()
    if requested and requested != commit:
        raise ValueError("Commit did not resolve exactly")
    report["commit"] = commit
    root = tmp / "source"
    archive = tmp / "source.tar"
    with archive.open("wb") as f:
        git("archive", "--format=tar", commit, stdout=f)
    if artifact is not None:
        if artifact.is_symlink() or not artifact.is_file():
            raise ValueError("Expected a regular release archive")
        with archive.open("rb") as baseline, artifact.open("rb") as source:
            expected = file_digest(baseline, "sha256").hexdigest()
            with archive.with_name("delivery.tar").open("xb") as copy:
                shutil.copyfileobj(source, copy)
        archive = archive.with_name("delivery.tar")
        with archive.open("rb") as delivery:
            if file_digest(delivery, "sha256").hexdigest() != expected:
                raise ValueError("Delivered archive differs from the fixed Git snapshot")
        report["artifact_sha256"] = expected
    with tarfile.open(archive) as tar:
        if any(not (item.isfile() or item.isdir()) for item in tar):
            raise ValueError("Only regular files and directories supported in the source archive")
        tar.extractall(root, filter="data")
    cwd = root / plan.get("cwd", ".")
    if not cwd.is_dir():
        raise ValueError("Missing cwd in the pinned commit")
    if plan.get("node_modules"):
        copy_dependencies(repo / plan.get("cwd", "."), cwd, pinned=False)
    return cwd


@contextmanager
def process(argv, cwd, env, log, *, project=False):
    if project and sys.platform == "darwin":
        # npm's offline switch alone does not cover framework-specific downloads.
        profile = """(version 1)
            (allow default)
            (deny network*)
            (allow network-outbound (remote ip "localhost:*"))
            (allow network-bind network-inbound (local ip "localhost:*"))
            (allow network* (local unix-socket) (remote unix-socket))
        """
        argv = ["/usr/bin/sandbox-exec", "-p", profile, *argv]
    with log.open("xb") as f:
        child = subprocess.Popen(argv, cwd=cwd, env=env, start_new_session=True,
                                 stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)
        try:
            yield child
        finally:
            # Reap the group leader before probing for remaining children. On
            # macOS signalling a group containing only a zombie raises EPERM.
            child.poll()
            try:
                os.killpg(child.pid, signal.SIGTERM)
                sleep(0.25)
                child.poll()
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait(timeout=5)


@contextmanager
def deadline(seconds):
    """Bound the full probe even when bytes arrive just before socket timeouts."""
    def expired(*_):
        raise Failed(f"Probe timed out after {seconds}s")

    previous = signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def request(port, probe, timeout):
    client = HTTPConnection(HOST, port, timeout=timeout)
    started = monotonic()
    try:
        body = json.dumps(probe["json"]).encode() if "json" in probe else None
        client.request(probe.get("method", "GET"), probe["path"], body,
                       {"Content-Type": "application/json"} if body else {})
        response = client.getresponse()
        data = response.read(4_194_305)
        elapsed = (monotonic() - started) * 1000
        if len(data) > 4_194_304:
            raise Failed("HTTP response larger than 4 MiB")
        return response.status, data, elapsed
    finally:
        client.close()


def check_launcher(log):
    if sys.platform == "darwin":
        with log.open("rb") as f:
            line = f.readline(500)
        if line.startswith(b"sandbox-exec:"):
            raise ValueError(line.decode(errors="replace").strip())


def wait_ready(child, port, path, timeout, log):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        if child.poll() is not None:
            check_launcher(log)
            raise Failed(f"Server exited before readiness ({child.returncode})")
        try:
            if request(port, {"path": path}, min(2, timeout))[0] == 200:
                return
        except (OSError, HTTPException):
            pass
        sleep(.1)
    raise Failed("Server readiness timed out")


def probe_http(port, probe, result, timeout):
    timings = result["samples_ms"] = []
    for _ in range(probe.get("samples", 1)):
        try:
            status, body, elapsed = request(port, probe, min(10, timeout))
        except (OSError, HTTPException) as exc:
            raise Failed(f"HTTP request failed: {exc}") from exc
        timings.append(elapsed)
        result.update(status_code=status, body_sha256=sha256(body).hexdigest())
        if status != probe.get("status", 200) or probe.get("contains", "").encode() not in body:
            raise Failed(f"Unexpected HTTP response on {probe['path']} ({status})")
    result["p95_ms"] = sorted(timings)[math.ceil(.95 * len(timings)) - 1]
    if "p95_ms" in probe and result["p95_ms"] > probe["p95_ms"]:
        raise Failed(f"HTTP p95 exceeded {probe['p95_ms']} ms on {probe['path']}")


def run_browser(origin, spec, tmp, out, result, timeout):
    payload = tmp / "browser-input.json"
    payload.write_text(json.dumps(dict(origin=origin, spec=spec, out=str(out))))
    env = {k: os.environ[k] for k in ("PATH", "HOME", "NODE_PATH", "PLAYWRIGHT_BROWSERS_PATH",
                                      "BENNY_PLAYWRIGHT_MODULE") if k in os.environ}
    env["TMPDIR"] = str(tmp)
    with process(["node", DRIVER, payload], tmp, env, out / "browser.log") as driver:
        code = driver.wait(timeout=timeout)
    data = json.loads((out / "browser.json").read_bytes())
    result.update(data)
    if code == 2:
        raise ValueError(data["error"])
    if code or data.get("error"):
        raise Failed(data.get("error") or "Browser driver failed")
    for name, magic in (("screenshot.png", b"\x89PNG"), ("video.webm", b"\x1aE\xdf\xa3")):
        with (out / name).open("rb") as f:
            if f.read(4) != magic:
                raise ValueError(f"Invalid {name}")


def run(plan, cwd, tmp, out, report):
    with socket.socket() as sock:
        if "server" in plan:
            sock.bind((HOST, 0))
        port = sock.getsockname()[1]
    db = tmp / "qa.sqlite"
    variables = {"python": sys.executable, "port": str(port), "host": HOST, "db": str(db)}

    def expand(value):
        for name, replacement in variables.items():
            value = value.replace("{" + name + "}", replacement)
        return value

    env = dict(PATH=os.environ["PATH"], HOME=str(tmp), TMPDIR=str(tmp), CI="1",
               NEXT_TELEMETRY_DISABLED="1", NEXT_DISABLE_SWC_WASM="1",
               NEXT_IGNORE_INCORRECT_LOCKFILE="1", npm_config_offline="true",
               npm_config_registry="http://127.0.0.1:0/", LANG="en_US.UTF-8")
    env.update({k: expand(v) for k, v in plan.get("env", {}).items()})
    env.update(PORT=str(port), HOST=HOST, HOSTNAME=HOST, QA_DB=str(db))
    timeout = plan.get("timeout_s", 120)

    @contextmanager
    def check(kind, **attrs):
        result = dict(kind=kind, **attrs)
        report["checks"].append(result)
        started = monotonic()
        try:
            yield result
            result["status"] = "passed"
        except (subprocess.TimeoutExpired, Failed) as exc:
            result["status"] = "failed"
            if isinstance(exc, subprocess.TimeoutExpired):
                raise Failed(f"{kind} timed out after {timeout}s") from exc
            raise
        except Exception:
            result["status"] = "blocked"
            raise
        finally:
            result["elapsed_ms"] = (monotonic() - started) * 1000

    for index, cmd in enumerate(plan.get("commands", [])):
        log = f"command-{index}.log"
        with check("command", argv=cmd, log=log) as result:
            with process(list(map(expand, cmd)), cwd, env, out / log, project=True) as child:
                result["exit"] = child.wait(timeout=timeout)
                if child.returncode:
                    check_launcher(out / log)
                    raise Failed(f"Command {index} exited with {child.returncode}")
    with ExitStack() as stack:
        if "server" in plan:
            server = plan["server"]
            origin = f"http://{HOST}:{port}"
            with check("server", origin=origin, log="server.log"), deadline(timeout):
                child = stack.enter_context(process(
                    list(map(expand, server["argv"])), cwd, env, out / "server.log", project=True))
                wait_ready(child, port, server["ready"], timeout, out / "server.log")
            for probe in plan.get("http", []):
                with check("http", probe=probe) as result, deadline(timeout):
                    probe_http(port, probe, result, timeout)
            if "browser" in plan:
                with check("browser", log="browser.log") as result:
                    run_browser(origin, plan["browser"], tmp, out, result, timeout)
            if child.poll() is not None:
                raise Failed("Server exited during checks")
        if "sqlite" in plan:
            with check("sqlite") as result:
                if db.is_symlink() or not db.is_file():
                    raise Failed("Expected the temporary SQLite database")
                conn = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=2)
                try:
                    stop = monotonic() + timeout
                    conn.set_progress_handler(lambda: int(monotonic() > stop), 1000)
                    rows = conn.execute(plan["sqlite"]["query"]).fetchmany(1001)
                    if any(isinstance(v, bytes) or (isinstance(v, float) and not math.isfinite(v))
                           for row in rows for v in row):
                        raise ValueError("Use finite numbers or text in SQLite results")
                    result["rows"] = [list(row) for row in rows]
                    if len(rows) > 1000 or result["rows"] != plan["sqlite"]["rows"]:
                        raise Failed("Unexpected SQLite rows")
                finally:
                    conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--map", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--commit")
    parser.add_argument("--artifact", type=Path, help="Use a release archive identical to the Git commit")
    args = parser.parse_args()
    report = dict(status="blocked", commit=None, map_sha256=None, checks=[], artifacts={}, error=None,
                  network=dict(platform=sys.platform,
                               project="sandbox-exec-loopback" if sys.platform == "darwin" else "host-policy",
                               browser="playwright-route-only"))
    out = args.out.absolute()
    try:
        out.mkdir(mode=0o700, parents=True, exist_ok=False)
    except OSError as exc:
        report["error"] = str(exc)
    else:
        try:
            raw = args.map.read_bytes()
            report["map_sha256"] = sha256(raw).hexdigest()
            plan = json.loads(raw, object_pairs_hook=unique_fields)
            json.dumps(plan, allow_nan=False)
            validate(plan)
            if "browser" not in plan:
                report["network"]["browser"] = "not-requested"
            (out / "map.json").write_bytes(raw)
            with TemporaryDirectory(prefix="project-qa-") as work:
                tmp = Path(work).resolve()
                cwd = snapshot(args.repo.resolve(), args.commit, plan, tmp, report, args.artifact)
                run(plan, cwd, tmp, out, report)
            report["status"] = "passed"
        except Failed as exc:
            report.update(status="failed", error=str(exc))
        except (OSError, ValueError, TypeError, tarfile.TarError, subprocess.SubprocessError,
                sqlite3.Error, RuntimeError, KeyboardInterrupt) as exc:
            report["error"] = str(exc) or type(exc).__name__
        for path in sorted(out.iterdir()):
            if path.is_file() and not path.is_symlink():
                with path.open("rb") as f:
                    report["artifacts"][path.name] = file_digest(f, "sha256").hexdigest()
        (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(report, ensure_ascii=False))
    return {"passed": 0, "failed": 1, "blocked": 2}[report["status"]]


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    sys.exit(main())
