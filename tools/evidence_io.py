"""Atomic evidence files and exclusive local leases for POSIX runners."""
from contextlib import contextmanager
from datetime import UTC, datetime
import fcntl
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


@contextmanager
def locked(path):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


class MonitorError(RuntimeError):
    """The monitor or a local work precondition is blocked."""


def _save(path, value):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(value, file, ensure_ascii=False, indent=2)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def _bind(path, value):
    if path.is_symlink():
        raise MonitorError("Expected a local monitor binding file")
    if path.exists():
        if json.loads(path.read_bytes()) != value:
            raise MonitorError(f"Monitor directory already has a different {path.stem} binding")
    else:
        _save(path, value)


def _log(path, phase, **fields):
    descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "a", encoding="utf-8") as file:
        json.dump(dict(phase=phase, observed_at=datetime.now(UTC).isoformat(), **fields), file)
        file.write("\n")
        file.flush()
        os.fsync(file.fileno())
