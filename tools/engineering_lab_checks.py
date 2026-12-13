"""Offer named checks to a worker. Only the local task owner supplies argv and UI steps."""
from hashlib import sha256
from pathlib import Path
import re
import socket
from tempfile import TemporaryDirectory

from arena import write
from benny_browser import media_manifest
from benny_case import comparable_suite
from benny_project import digests
from engineering_lab_env import NODE, check_disclosure, invoke, require
import project_qa as qa


def configure(project, files, spec):
    names = {}
    suffixes = NODE if project["driver"] == "node" else (".py",)

    def trusted_entry(name):
        require(isinstance(name, str) and name in files and name.endswith(suffixes)
                and name not in project["editable"], "Checks require a read-only selected script")

    for kind in ("terminal", "browser"):
        if kind not in spec:
            continue
        require("files" in spec and "editable" in spec, "Checks require explicit files and editable")
        items = spec[kind]
        require(isinstance(items, dict) and 1 <= len(items) <= 4, "Expected 1–4 named checks per tool")
        for name, item in items.items():
            require(re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", name), "Invalid check name")
            if kind == "terminal":
                qa.fields(item, "argv", "diagnostic")
                argv = item["argv"]
                require(isinstance(argv, list) and 1 <= len(argv) <= 12
                        and all(isinstance(v, str) and 0 < len(v.encode()) <= 256
                                and not re.search(r"[\x00-\x1f]", v) for v in argv)
                        and type(item.get("diagnostic", False)) is bool, "Invalid terminal arguments")
                trusted_entry(argv[0])
            else:
                qa.fields(item, "entry steps")
                trusted_entry(item["entry"])
                steps = item["steps"]
                require(isinstance(steps, list) and 2 <= len(steps) <= 8
                        and any(s.get("op") in ("click", "fill") for s in steps if isinstance(s, dict)),
                        "Expected an interaction and a visible result")
                qa.validate(dict(server=dict(argv=[item["entry"]], ready="/"),
                                 browser=dict(path="/", steps=steps)))
                require(all(re.fullmatch(r"#[a-zA-Z][\w-]{0,80}|button|output", s["selector"])
                            and len(s.get("value", "").encode()) <= 512 for s in steps)
                        and steps[-1]["value"].strip(), "Expected bounded #id, button or output checks")
        names[kind] = sorted(items)
    return names


def _terminal(item, files, libs, project, out):
    target, *args = item["argv"]
    run = comparable_suite(invoke(files, libs, project, "script", target=target, args=args))
    write(out / "command.json", run)
    summary = dict(exit=run["exit"])
    if item.get("diagnostic"):
        try:
            check_disclosure(run)
        except ValueError:
            summary["diagnostic"] = "withheld"
        else:
            summary["diagnostic"] = (run["stderr"] or run["stdout"]).strip()[-400:]
    return summary


def _browser(item, files, libs, spec, out):
    import lab_bootstrap as bootstrap

    entry = item["entry"]
    app = bootstrap.discover({entry: files[entry]})
    with TemporaryDirectory(prefix="lab-check-") as folder:
        tmp = Path(folder).resolve()
        src, scratch, loaded = bootstrap.prepare(tmp, files, app, spec.get("packages", []))
        require(loaded == digests(libs), "Changed browser dependencies")
        with socket.socket() as sock:
            sock.bind((qa.HOST, 0))
            port = sock.getsockname()[1]
        argv = bootstrap.launcher(app, src, scratch, port)
        env = dict(PORT=str(port), HOST=qa.HOST, HOME=str(scratch), TMPDIR=str(scratch), LC_ALL="C")
        log = out / "server.log"
        if app["driver"] == "node":
            argv[argv.index("-p")+1] += '(allow file-read-metadata (literal (param "LOG")))\n'
            argv[1:1] = ["-D", f"LOG={log}"]
        with qa.process(argv, src, env, log) as child:
            result = {}
            try:
                qa.wait_ready(child, port, "/", 10, log)
            except qa.Failed:
                return dict(exit=1, reason="server_not_ready")
            try:
                qa.run_browser(f"http://{qa.HOST}:{port}", dict(path="/", steps=item["steps"]),
                               tmp, out, result, 60)
            except qa.Failed:
                reason = ("blocked_request" if result["blocked"] else "page_error" if result["page_errors"]
                          else "step_failed")
                return dict(exit=1, reason=reason, step=len(result["steps"]))
            require(child.poll() is None, "Server exited while browsing")
            return dict(exit=0, steps=len(result["steps"]))


def _evidence(folder, kind, summary):
    require(not folder.is_symlink(), "Invalid check folder")
    if kind == "browser" and summary.get("reason") == "server_not_ready":
        return {}
    path = folder / ("command.json" if kind == "terminal" else "browser.json")
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 4_194_304,
            "Invalid check evidence")
    hashes = {path.name: sha256(path.read_bytes()).hexdigest()}
    if kind == "browser":
        hashes.update(media_manifest(folder))
    return hashes


def run(kind, name, files, libs, project, spec, folder, replay, report):
    require(name in project.get("checks", {}).get(kind, []), "Unknown or unapproved check")
    item = spec[kind][name]
    evidence = folder / f"{kind}-{name}"
    with TemporaryDirectory() as tmp:
        out = Path(tmp).resolve() if replay else evidence
        if not replay:
            out.mkdir(mode=0o700)
        summary = (_terminal(item, files, libs, project, out) if kind == "terminal" else
                   _browser(item, files, libs, spec, out))
        hashes = _evidence(out, kind, summary)
        if replay:
            # Fresh browser video, port and timing vary. Verify original bytes separately.
            recorded = _evidence(evidence, kind, summary)
            if kind == "terminal":
                require(recorded == hashes, "Terminal output changed on replay")
            hashes = recorded
    record = dict(tool=kind, name=name, **summary)
    report.setdefault("checks", []).append(dict(round=report["rounds"], result=record, sha256=hashes))
    return record
