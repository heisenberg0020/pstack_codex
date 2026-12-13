"""Run a Python or Node CLI in an OS sandbox over a disposable source tree."""
from contextlib import suppress
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile


_MAX_BYTES = 256 * 1024
_STARTED = b"benny-sandbox-ready\n"
_PROFILE = """
(version 1)
(deny default)
(import "dyld-support.sb")
(allow sysctl-read)
(allow process-exec (literal (param "PY")))
(allow process-fork)
(allow file-read-metadata (path-ancestors (param "PY")) (path-ancestors (param "SRC")))
(allow file-read* file-map-executable
    (literal (param "PY"))
    (subpath (param "LIB"))
    (subpath "/System/Library")
    (subpath "/usr/lib"))
(allow file-read* (subpath (param "SRC")) (literal "/dev/urandom") (literal "/dev/random"))
(allow file-read* file-write* (literal "/dev/null") (subpath (param "TMP")))
"""
_NODE_PROFILE = """
(allow process-exec (literal (param "NODE")))
(allow file-read-metadata (path-ancestors (param "NODE")))
(allow file-read* file-map-executable (literal (param "NODE")))
"""

# Run before any project imports. The marker distinguishes a denied sandbox launch
# from a CLI that correctly exits with a nonzero status on the reported input.
_BOOTSTRAP = """
import os, resource, sys
for kind, limit in [(resource.RLIMIT_CORE, 0), (resource.RLIMIT_FSIZE, int(sys.argv[1])),
                    (resource.RLIMIT_CPU, int(sys.argv[2]))]:
    resource.setrlimit(kind, (limit, limit))
os.write(2, %r)
try:
    os.execv(sys.argv[3], sys.argv[3:])
except OSError:
    os.lseek(2, 0, os.SEEK_SET)
    raise
""" % _STARTED


def _command(root, scratch, python, node):
    lib = Path(sys.base_prefix).resolve() / "lib"
    if sys.platform == "darwin":
        command = ["/usr/bin/sandbox-exec", "-D", f"PY={python}", "-D", f"LIB={lib}",
                   "-D", f"SRC={root}", "-D", f"TMP={scratch}"]
        if node is not None:
            command.extend(["-D", f"NODE={node}"])
        profile = _PROFILE + _NODE_PROFILE if node is not None else _PROFILE
        return [*command, "-p", profile, python]
    if sys.platform == "linux":
        if not Path("/usr/bin/bwrap").is_file():
            raise RuntimeError("Benny requires bubblewrap (/usr/bin/bwrap)")
        command = ["/usr/bin/bwrap", "--unshare-all", "--new-session", "--die-with-parent",
                   "--cap-drop", "ALL", "--dev", "/dev", "--tmpfs", "/tmp"]
        paths = [Path("/lib"), Path("/lib64"), Path("/usr/lib"), lib, python]
        if node is not None:
            paths.append(node)
        for path in dict.fromkeys(paths):
            if path.exists():
                command.extend(["--ro-bind", path, path])
        return [*command, "--ro-bind", root, "/app", "--chdir", "/app", "--", python]
    raise RuntimeError("Benny requires macOS sandbox-exec or Linux bubblewrap")


def _source_root(root, argv, timeout):
    root = root.resolve(strict=True)
    if not root.is_dir() or (root / ".git").exists() or not argv or timeout < 1:
        raise RuntimeError("Expected a disposable source tree, an entry point and a timeout")
    return root


def _valid_script(root, arg, suffixes):
    entry = Path(arg)
    return (not entry.is_absolute() and entry.suffix in suffixes and not arg.startswith("-")
            and (root / entry).is_file() and (root / entry).resolve().is_relative_to(root))


def run_python(root: Path, argv: list[str], stdin: str, timeout: int = 10) -> dict:
    """Only trusted project settings select the entry point. Reports supply stdin."""
    root = _source_root(root, argv, timeout)
    if argv[:2] != ["-m", "unittest"]:
        if not _valid_script(root, argv[0], {".py"}):
            raise RuntimeError("Expected a relative Python script or -m unittest")
    return _run(root, ["-ESB", "-X", "utf8", *argv], stdin, timeout)


def run_node(root: Path, argv: list[str], stdin: str, timeout: int = 10) -> dict:
    """Run a tree-local JavaScript entry point with the host's Node runtime."""
    root = _source_root(root, argv, timeout)
    if not _valid_script(root, argv[0], {".js", ".mjs", ".cjs"}):
        raise RuntimeError("Expected a relative Node script (.js, .mjs or .cjs)")
    search = [part for part in os.get_exec_path() if Path(part).is_absolute()
              and not Path(part).resolve().is_relative_to(root)]
    command = shutil.which("node", path=os.pathsep.join(search)) if search else None
    if command is None or (node := Path(command).resolve()).is_relative_to(root):
        raise RuntimeError("Benny requires Node installed outside the source tree on the host PATH")
    return _run(root, ["--", *argv], stdin, timeout, node=node)


def _run(root, argv, stdin, timeout, *, node=None):
    python = Path(sys.executable).resolve()
    with TemporaryDirectory() as tmp, TemporaryFile() as src, TemporaryFile() as out, TemporaryFile() as err:
        scratch = Path(tmp).resolve()
        home = "/tmp" if sys.platform == "linux" else str(scratch)
        env = {"HOME": home, "TMPDIR": home, "LC_ALL": "C"}
        command = _command(root, scratch, python, node)
        command.extend(["-IBS", "-c", _BOOTSTRAP, str(_MAX_BYTES + len(_STARTED) + 1),
                        str(timeout), node or python, *argv])
        src.write(stdin.encode())
        src.seek(0)
        try:
            child = subprocess.Popen(command, cwd=root, env=env, stdin=src, stdout=out,
                                     stderr=err, start_new_session=True)
        except OSError as exc:
            raise RuntimeError(f"Cannot start Benny sandbox: {exc}") from exc
        with child:
            try:
                child.wait(timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError("Benny sandbox timed out") from exc
            finally:
                with suppress(ProcessLookupError):
                    os.killpg(child.pid, signal.SIGKILL)

        out.seek(0)
        err.seek(0)
        stdout, stderr = out.read(_MAX_BYTES + 1), err.read(_MAX_BYTES + len(_STARTED) + 1)
        if not stderr.startswith(_STARTED):
            raise RuntimeError(f"Benny sandbox unavailable: {stderr[:500].decode(errors='replace')}")
        stderr = stderr[len(_STARTED):]
        if max(len(stdout), len(stderr)) > _MAX_BYTES or child.returncode < 0:
            raise RuntimeError("Benny sandbox exceeded output limits or was terminated")
        return {"exit": child.returncode, "stdout": stdout.decode(), "stderr": stderr.decode()}
