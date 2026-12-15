"""Check the vendored pstack and its local tools without installing anything."""
import argparse
from io import BytesIO
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory


PACKAGE = Path(__file__).resolve().parents[1] / "vendor/pstack"
TREE = "dfb3ecd368c3a4cd2ec63e13f78d04cbb7d79473"
RUNTIME_TREE = "c0ec294b099845800830d9bf8447860619f6cd00"
CODEX = PACKAGE / "docs/harness/codex"


def git_id(kind, data):
    return hashlib.sha1(f"{kind} {len(data)}\0".encode() + data).digest()


def source_tree(directory):
    """Hash actual Git entries, including executable bits, even outside a checkout."""
    if directory.is_symlink():
        raise ValueError(f"unexpected symlink: {directory}")
    entries = []
    for path in directory.iterdir():
        if path.name in {".DS_Store", "node_modules"}:
            continue
        name = os.fsencode(path.name)
        if path.is_symlink():
            raise ValueError(f"unexpected symlink: {path}")
        if path.is_dir():
            key, mode, oid = name + b"/", b"40000", source_tree(path)
        elif path.is_file():
            key = name
            mode = b"100755" if path.stat().st_mode & 0o100 else b"100644"
            oid = git_id("blob", path.read_bytes())
        else:
            raise ValueError(f"unexpected file type: {path}")
        entries.append((key, mode + b" " + name + b"\0" + oid))
    return git_id("tree", b"".join(entry for _, entry in sorted(entries)))


PROBE = r"""
import { writeFileSync } from 'node:fs';
import { zstdCompressSync } from 'node:zlib';
import { readRollout } from './sessions.mjs';
const file = process.argv[2];
const parts = ['{"test":1}\n', '{"test":2}\n'];
writeFileSync(file, Buffer.concat(parts.map(s => zstdCompressSync(Buffer.from(s)))));
let decoded = '';
for await (const part of readRollout(file)) decoded += part;
if (decoded !== parts.join('')) throw Error('Incomplete Zstd read');
console.log(process.version);
"""


def find_node():
    with TemporaryDirectory() as tmp:
        for node in (shutil.which("node"), "/Applications/ChatGPT.app/Contents/Resources/node"):
            if node and os.access(node, os.X_OK):
                result = subprocess.run(
                    [node, "--input-type=module", "-", Path(tmp) / "fixture.jsonl.zst"],
                    input=PROBE, text=True, capture_output=True, cwd=CODEX, timeout=10,
                )
                if result.returncode == 0 and result.stdout.startswith("v"):
                    return node, result.stdout.strip()
    raise ValueError("No Node passed readRollout. Use Node 24.22+ (24.x) or 26.10+")


def check_watcher():
    scripts = PACKAGE / "skills/poteto-mode/scripts"
    # bootstrap.ts runs bun install unless both the dependency and its lock key match.
    modules = scripts / "node_modules"
    stamp = modules / ".poteto-mode-tools-install-key"
    key = hashlib.sha256((scripts / "package.json").read_bytes() + b"\0"
                         + (scripts / "bun.lock").read_bytes()).hexdigest()
    if not ((modules / "commander/package.json").is_file()
            and stamp.is_file() and stamp.read_text().strip() == key):
        raise ValueError("watch-pr dependencies missing or stale. Set them up before the offline check")
    output = subprocess.check_output(
        ["bun", "--no-install", "watch-pr/watch-pr", "--help"], cwd=scripts, text=True, timeout=15
    )
    if "--status-only" not in output:
        raise ValueError("Unexpected watch-pr help")


def export_plugin(repo, oid, destination):
    """Materialize the unchanged upstream package from a full clone, without networking."""
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(destination)
    raw = subprocess.check_output(["git", "--no-replace-objects", "archive", "--format=tar", oid],
                                  cwd=repo, env={**os.environ, "GIT_NO_LAZY_FETCH": "1"},
                                  stderr=subprocess.PIPE, timeout=60)
    with TemporaryDirectory(dir=destination.parent) as tmp:
        folder = Path(tmp) / "plugin"
        with tarfile.open(fileobj=BytesIO(raw)) as archive:
            archive.extractall(folder, filter="data")
        if source_tree(folder).hex() != oid:
            raise ValueError("Export does not match the pinned Git tree")
        folder.rename(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-only", action="store_true", help="Skip local Node and Bun checks")
    parser.add_argument("--export-plugin", type=Path, metavar="NEW_PATH",
                        help="Export original pstack 0.15.51 from a full clone")
    parser.add_argument("helper", nargs="?", choices=["sessions", "worktree-audit"])
    parser.add_argument("args", nargs=argparse.REMAINDER)
    opts = parser.parse_args()
    if opts.export_plugin:
        if opts.helper or opts.source_only:
            parser.error("Run --export-plugin separately")
        dest = opts.export_plugin.resolve()
        repo = PACKAGE.parents[1]
        if dest.is_relative_to(repo):
            parser.error("Choose an output path outside the checkout")
        try:
            export_plugin(repo, TREE, opts.export_plugin)
        except subprocess.CalledProcessError as exc:
            raise ValueError("Original pstack tree missing. Use a full clone with commit 5d300fb") from exc
        print(f"PASS pstack {TREE}")
        return
    if opts.source_only and opts.helper:
        parser.error("--source-only cannot run a helper")
    actual = source_tree(PACKAGE).hex()
    if actual != RUNTIME_TREE:
        raise ValueError(f"pstack runtime mismatch: expected {RUNTIME_TREE}, found {actual}")
    if opts.helper:
        node, _ = find_node()
        os.execv(node, [node, str(CODEX / f"{opts.helper}.mjs"), *opts.args])
    print(f"PASS pstack runtime {actual}")
    if not opts.source_only:
        node, version = find_node()
        print(f"PASS readRollout {version} ({node})")
        check_watcher()
        print("PASS bun watch-pr --help")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"FAIL {exc}")
