"""Store and compare local Benny evidence without importing its runners."""
import hashlib
import json
import re


def fingerprint(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()


def save(path, value):
    fresh = path.with_suffix(".tmp")
    with fresh.open("x", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
        f.write("\n")
    fresh.replace(path)


def read(path):
    return json.loads(path.read_bytes())


def read_bytes(path, limit):
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ValueError("Expected a bounded regular local file")
    with path.open("rb") as f:
        data = f.read(limit + 1)
    if not 0 < len(data) <= limit:
        raise ValueError("File changed or exceeded size limit")
    return data


def comparable_suite(suite):
    # unittest includes wall time in otherwise deterministic output.
    result = suite.copy()
    for k in ("stderr", "stdout"):
        result[k] = re.sub(r"(?m)^(Ran [0-9]+ tests? in )[0-9.]+s$", r"\1<elapsed>", suite[k])
    return result
