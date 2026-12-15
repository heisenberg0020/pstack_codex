"""Inspect a trusted Git snapshot, then check an explicit offline stack in a disposable copy."""
import argparse
from base64 import b64decode
from contextlib import ExitStack, closing
from graphlib import TopologicalSorter
from hashlib import file_digest, sha256
from http.client import HTTPConnection, HTTPException
from http.cookiejar import CookieJar
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.request import Request
import venv
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engineering_lab_env as env
import engineering_lab as lab
from engineering_lab_env import require
import lab_bootstrap as boot
import project_qa as qa

LOCKS = {"requirements.txt", "requirements.lock", "package-lock.json"}
MANIFESTS = LOCKS | {"package.json", "pyproject.toml", "uv.lock", "poetry.lock",
                     "pnpm-lock.yaml", "yarn.lock", "compose.yaml", "docker-compose.yml"}


def inspect(src, commit):
    """Suggest service names and edges, without importing project modules or running scripts."""
    files = sorted(p.relative_to(src).as_posix() for p in src.rglob("*") if p.is_file())
    found, urls = {}, {}
    for name in files:
        if not env.safe(name) or not name.endswith((".py", *env.NODE)) or env.tested_path(name):
            continue
        if (src / name).stat().st_size > 1_048_576:
            continue
        try:
            text = (src / name).read_text(encoding="utf-8")
            boot.discover({name: text})
        except (SyntaxError, ValueError):
            continue
        path = Path(name)
        key = path.parent.name if path.stem in ("server", "index", "main") and path.parent.name else path.stem
        key = re.sub("[^a-z0-9_]", "_", key.lower())[:30]
        if not key[0].isalpha() or key in found:
            key = f"service_{len(found)}"
            while key in found:
                key += "_"
        found[key] = dict(entry=name, ready="/")
        urls[key] = re.findall(r"\b([A-Z][A-Z0-9_]*)_URL\b", text)
    for name, service in found.items():
        service["depends_on"] = sorted({n.lower() for n in urls[name] if n.lower() in found})
    return dict(commit=commit, services=found), dict(
        manifests=[p for p in files if Path(p).name in MANIFESTS],
        sql=[p for p in files if p.endswith(".sql")])


def validate(src, plan):
    qa.fields(plan, "commit services", "http login sqlite timeout_s")
    qa.number(plan.get("timeout_s", 30), 1, 300)
    services = plan["services"]
    require(isinstance(services, dict) and 1 <= len(services) <= 12, "Expected 1–12 services")
    graph = TopologicalSorter()
    for name, svc in services.items():
        require(re.fullmatch("[a-z][a-z0-9_]{0,39}", name), "Invalid service name")
        qa.fields(svc, "entry ready", "depends_on")
        entry = svc["entry"]
        require(env.safe(entry) and entry.endswith((".py", *env.NODE)) and (src / entry).is_file(),
                "Expected a tracked Python or Node entry")
        qa.local_path(svc["ready"])
        deps = svc.get("depends_on", [])
        require(isinstance(deps, list) and len(set(deps)) == len(deps) and set(deps) <= services.keys(),
                "Missing or duplicate service dependency")
        graph.add(name, *deps)
    if "sqlite" in plan:
        db = plan["sqlite"]
        qa.fields(db, "seed query rows")
        seed = db["seed"]
        require(isinstance(seed, str) and re.fullmatch(r"[\w.-]+(/[\w.-]+)*\.sql", seed)
                and ".." not in Path(seed).parts and (src / seed).is_file(), "Expected a tracked SQL seed")
        require(re.match(r"\s*SELECT\b", db["query"], re.I) and isinstance(db["rows"], list)
                and len(db["rows"]) <= 1000, "Expected SELECT and bounded result rows")
    if "login" in plan:
        login = plan["login"]
        qa.fields(login, "service path protected contains", "denied")
        require(login["service"] in services and login.get("denied", 401) in (401, 403)
                and isinstance(login["contains"], str) and login["contains"], "Invalid login check")
        qa.local_path(login["path"])
        qa.local_path(login["protected"])
    checks = plan.get("http", [])
    require(isinstance(checks, list) and len(checks) <= 30, "Too many checks")
    for probe in checks:
        qa.fields(probe, "service path contains", "status")
        require(probe["service"] in services and isinstance(probe["contains"], str)
                and probe["contains"], "Invalid probe")
        qa.local_path(probe["path"])
        qa.number(probe.get("status", 200), 100, 599)
    return list(graph.static_order())


def install_python(lock, wheels, python):
    require(wheels and wheels.is_dir(), "Provide an offline --wheels directory")
    for line in lock.read_text().replace("\\\n", "").splitlines():
        line = line.split("#", 1)[0].strip()
        require(not line or re.fullmatch(r"[\w.-]+==[\w.+!-]+(?:\s+--hash=sha256:[a-f0-9]{64})+", line),
                "Use exact versions and SHA-256 for every wheel, including transitive dependencies")
    return [sys.executable, "-IB", "-m", "pip", "--python", python, "--disable-pip-version-check",
            "install", "--no-index", "--only-binary=:all:", "--no-cache-dir", "--require-hashes",
            "--find-links", wheels.resolve(), "-r", lock]


def install_node(lock, cache, offline):
    data = json.loads(lock.read_bytes(), object_pairs_hook=qa.unique_fields)
    require(data["lockfileVersion"] in (2, 3) and isinstance(data["packages"], dict),
            "Expected an npm v2/v3 lockfile")
    for name, package in data["packages"].items():
        if name == "":
            continue
        require(isinstance(package, dict) and isinstance(package.get("integrity"), str)
                and isinstance(package.get("resolved"), str), "Invalid locked package")
        resolved = package.get("resolved", "")
        require(name.startswith("node_modules/") and ".." not in Path(name).parts
                and not package.get("link") and package.get("integrity", "").startswith("sha512-"),
                "Use integrity-pinned npm packages without links")
        digest = b64decode(package["integrity"][7:], validate=True).hex()
        require(len(digest) == 128, "Invalid SHA-512 integrity")
        if resolved.startswith("file:"):
            path = resolved[5:]
            require(re.fullmatch(r"[\w./-]+\.tgz", path) and not Path(path).is_absolute()
                    and ".." not in Path(path).parts, "Use a relative tarball in the repository")
            archive = lock.parent / path
        else:
            require(resolved.startswith("https://registry.npmjs.org/") and cache,
                    "Provide --npm-cache for registry packages")
            path = Path("_cacache/content-v2/sha512", digest[:2], digest[2:4], digest[4:])
            archive = offline / path
            archive.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(cache / path, archive)
        with archive.open("rb") as f:
            require(file_digest(f, "sha512").hexdigest() == digest, "npm package integrity mismatch")
    return ["npm", "ci", "--offline", "--ignore-scripts", "--no-audit", "--no-fund",
            "--no-update-notifier", "--cache", offline]


def provision(src, plan, args, tmp, env_vars, report):
    python = tmp / "venv/bin/runner"
    if any(s["entry"].endswith(".py") for s in plan["services"].values()):
        venv.EnvBuilder(with_pip=False, symlinks=True).create(tmp / "venv")
        python.symlink_to(Path(sys.executable).resolve())
    installed = report["dependencies"] = {}
    for service in plan["services"].values():
        entry = src / service["entry"]
        is_python = entry.suffix == ".py"
        names = ("requirements.lock", "requirements.txt") if is_python else ("package-lock.json",)
        folders = entry.parents[:len(entry.relative_to(src).parts)]
        lock = next((d / n for d in folders for n in names if (d / n).is_file()), None)
        if not lock:
            if not is_python:
                for folder in folders:
                    manifest = folder / "package.json"
                    if manifest.is_file():
                        package = json.loads(manifest.read_bytes())
                        require(isinstance(package, dict) and not package.get("dependencies"),
                                "Missing package-lock.json")
            continue
        key = str(lock.relative_to(src))
        if key in installed:
            continue
        if is_python:
            require(not any(Path(k).name in names for k in installed), "Use one shared Python lockfile")
            argv = install_python(lock, args.wheels, python)
        else:
            argv = install_node(lock, args.npm_cache, tmp / "npm-cache")
        report["step"] = "install " + key
        log = tmp / f"install-{len(installed)}.log"
        with qa.process(argv, lock.parent, env_vars, log, project=True) as child:
            if child.wait(timeout=plan.get("timeout_s", 30)):
                qa.check_launcher(log)
                raise ValueError(f"Offline install failed for {key}, check lock, cache and runtime")
        installed[key] = sha256(lock.read_bytes()).hexdigest()


def sqlite_step(path, src, spec, seed, timeout):
    require(not path.is_symlink() and (not path.exists() if seed else path.is_file()),
            "Invalid disposable SQLite path")
    with closing(sqlite3.connect(path, timeout=2)) as db:
        stop = monotonic() + timeout
        db.set_progress_handler(lambda: int(monotonic() >= stop), 1000)
        db.set_authorizer(lambda action, *_: sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_ATTACH
                          else sqlite3.SQLITE_OK)
        if seed:
            db.executescript((src / spec["seed"]).read_text())
        else:
            db.execute("PRAGMA query_only=ON")
            rows = db.execute(spec["query"]).fetchmany(1001)
            if [list(row) for row in rows] != spec["rows"]:
                raise qa.Failed("Unexpected SQLite rows")


def session(port, spec, user, password, checks):
    def fetch(path, payload=None, jar=None):
        client = HTTPConnection(qa.HOST, port, timeout=5)
        try:
            data = json.dumps(payload).encode() if payload else None
            request = Request(f"http://{qa.HOST}:{port}{path}", data, {"Content-Type": "application/json"})
            if jar is not None and payload is None:
                jar.add_cookie_header(request)
                if not request.has_header("Cookie"):
                    raise qa.Failed("No usable session cookie for the protected endpoint")
            client.request(request.get_method(), path, data, dict(request.header_items()))
            response = client.getresponse()
            if jar is not None:
                jar.extract_cookies(response, request)
            body = response.read(1_048_577)
            require(len(body) <= 1_048_576, "Response too large")
            checks.append(response.status)
            return response.status, body
        finally:
            client.close()

    protected, denied = spec["protected"], spec.get("denied", 401)
    if fetch(protected)[0] != denied:
        raise qa.Failed("Protected endpoint did not reject anonymous access")
    cookies = CookieJar()
    status, _ = fetch(spec["path"], dict(username=user, password=password), cookies)
    if status // 100 != 2 or not len(cookies):
        raise qa.Failed("Test login failed to issue a session")
    status, body = fetch(protected, jar=cookies)
    if status != 200 or spec["contains"].encode() not in body or fetch(protected)[0] != denied:
        raise qa.Failed("Session check failed")


def exercise(src, plan, order, tmp, report):
    timeout = plan.get("timeout_s", 30)
    db = tmp / "scratch/test.sqlite"
    if "sqlite" in plan:
        report["step"] = "seed SQLite"
        with qa.deadline(timeout):
            sqlite_step(db, src, plan["sqlite"], True, timeout)
    origins, children = {}, {}
    user, password = "pstack-test", secrets.token_urlsafe(24)
    with ExitStack() as stack:
        for name in order:
            report["step"] = f"start {name}"
            svc = plan["services"][name]
            deps = svc.get("depends_on", [])
            with socket.socket() as sock:
                sock.bind((qa.HOST, 0))
                port = sock.getsockname()[1]
            log = tmp / (name + ".log")
            node = svc["entry"].endswith(env.NODE)
            project = dict(entry=svc["entry"], driver="node" if node else "python")
            argv = boot.launcher(project, src, db.parent, port)
            profile = argv.index("-p") + 1
            for dep in deps:
                argv[profile] += f'\n(allow network-outbound (remote ip "localhost:{origins[dep]}"))\n'
            if node:
                argv[profile] += '(allow file-read-metadata (literal (param "LOG")))\n'
                argv[1:1] = ["-D", f"LOG={log}"]
            vars = dict(HOST=qa.HOST, PORT=str(port), HOME=str(db.parent), TMPDIR=str(db.parent),
                        QA_DB=str(db), LC_ALL="C")
            for dep in deps:
                vars[dep.upper() + "_URL"] = f"http://{qa.HOST}:{origins[dep]}"
            if plan.get("login", {}).get("service") == name:
                vars.update(QA_USER=user, QA_PASSWORD=password)
            child = stack.enter_context(qa.process(argv, src, vars, log))
            with qa.deadline(timeout):
                qa.wait_ready(child, port, svc["ready"], timeout, log)
            origins[name], children[name] = port, child
            report["started"].append(dict(name=name, port=port))
        for probe in plan.get("http", []):
            name = probe["service"]
            report["step"] = f"probe {name}"
            result = dict(service=name)
            report["http"].append(result)
            with qa.deadline(timeout):
                qa.probe_http(origins[name], probe, result, timeout)
        if "login" in plan:
            report["step"] = "check login"
            name = plan["login"]["service"]
            with qa.deadline(timeout):
                try:
                    session(origins[name], plan["login"], user, password, report["session"])
                except (HTTPException, ValueError) as exc:
                    raise qa.Failed("Invalid test login response") from exc
        if "sqlite" in plan:
            report["step"] = "check SQLite"
            with qa.deadline(timeout):
                sqlite_step(db, src, plan["sqlite"], False, timeout)
            report["sqlite"] = "passed"
        for name, child in children.items():
            if child.poll() is not None:
                raise qa.Failed(f"Service exited during verification: {name}")


def run(args, report):
    repo = args.repo.resolve(strict=True)
    head = lab.git(repo, "rev-parse", "HEAD").strip()
    files = env.tracked(repo, head)
    require(not any(env.PRIVATE.search(p) or Path(p).name in {".npmrc", ".netrc", "npm-shrinkwrap.json"}
                    for p in files), "Use a clean snapshot without credential files or installed packages")
    with TemporaryDirectory(prefix="pstack-services-") as directory:
        tmp = Path(directory).resolve()
        src = qa.snapshot(repo, head, {}, tmp, report)
        template, report["discovery"] = inspect(src, head)
        if not args.map:
            lab.write(args.out / "plan.json", template)
            report.update(status="inspected", step="plan")
            return
        raw = args.map.read_bytes()
        plan = json.loads(raw, object_pairs_hook=qa.unique_fields)
        require(plan["commit"] == head, "Plan commit differs from HEAD")
        report["map_sha256"] = sha256(raw).hexdigest()
        order = validate(src, plan)
        require(sys.platform == "darwin", "Local service sandbox requires macOS")
        if args.lab:
            report["step"] = "replay candidate"
            _, original = env.load(repo, head, lab.spec_from(args.input), False)
            require(all((src / p).read_bytes() == text.encode() for p, text in original.items()),
                    "Git snapshot does not match the tested source files")
            updated, report["patch_sha256"] = boot.patched(repo, args.input, args.lab, original, head)
            for name, text in updated.items():
                if original.get(name) != text:
                    path = src / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(text.encode())
        scratch = tmp / "scratch"
        scratch.mkdir()
        vars = dict(PATH=os.environ["PATH"], HOME=str(scratch), TMPDIR=str(scratch), CI="1",
                    PIP_CONFIG_FILE=os.devnull, NPM_CONFIG_USERCONFIG=os.devnull,
                    NPM_CONFIG_OFFLINE="true", NPM_CONFIG_GLOBALCONFIG=str(tmp / "global.npmrc"))
        provision(src, plan, args, tmp, vars, report)
        exercise(src, plan, order, tmp, report)
        require(lab.git(repo, "rev-parse", "HEAD").strip() == head, "Checkout moved during checks")
        verified = bool(plan.get("http") or plan.get("login") or plan.get("sqlite"))
        report.update(status="passed" if verified else "ready_only", step="complete")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("repo", "out", "map", "wheels", "npm-cache", "input", "lab"):
        parser.add_argument("--" + name, type=Path, required=name in ("repo", "out"))
    args = parser.parse_args(argv)
    if bool(args.lab) != bool(args.input) or args.lab and not args.map:
        parser.error("Use --lab with --input and --map for local candidate verification")
    args.out = args.out.resolve()
    if args.out.is_relative_to(args.repo.resolve()) or args.out.exists():
        parser.error("Use a new evidence directory outside the project")
    args.out.mkdir(mode=0o700, parents=True)
    report = dict(status="blocked", step="inspect", started=[], http=[], session=[])
    try:
        run(args, report)
    except qa.Failed as exc:
        report.update(status="failed", error=str(exc))
    except (OSError, SyntaxError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error,
            subprocess.SubprocessError, HTTPException, tarfile.TarError, zipfile.BadZipFile) as exc:
        report.update(status="blocked", error=str(exc))
    lab.write(args.out / "report.json", report)
    print(json.dumps(report, ensure_ascii=False))
    return {"passed": 0, "failed": 1, "blocked": 2, "inspected": 0, "ready_only": 0}[report["status"]]


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    sys.exit(main())
