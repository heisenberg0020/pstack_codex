"""Exercise Node CLI execution in the OS sandbox with synthetic inputs."""
import os
from pathlib import Path
from runpy import run_path
import socket
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


run_node = run_path(Path(__file__).resolve().parents[1] / "tools/benny_sandbox.py")["run_node"]


class NodeSandboxTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.parent = Path(tmp.name).resolve()
        self.root = self.parent / "app"
        self.root.mkdir()
        self.cli = self.root / "app.js"
        self.cli.write_text("console.log('OK')")

    def require_sandbox(self):
        try:
            result = run_node(self.root, [self.cli.name], "")
        except RuntimeError as exc:
            reason = str(exc)
            if any(fragment in reason for fragment in (
                "Benny requires Node", "sandbox_apply: Operation not permitted",
                "requires bubblewrap", "bwrap: Creating new namespace failed",
                "bwrap: No permissions to create new namespace",
            )):
                self.skipTest(reason)
            raise
        self.assertEqual(result, {"exit": 0, "stdout": "OK\n", "stderr": ""})

    def test_script_flags_outside_entries_and_project_runtime_are_rejected(self):
        outside = self.parent / "outside.js"
        outside.write_text("console.log('outside')")
        (self.root / "escape.js").symlink_to(outside)
        for argv in ([], ["-e", "console.log(1)"], ["--require", self.cli.name],
                     [str(self.cli)], ["../outside.js"], ["escape.js"]):
            with self.subTest(argv=argv), self.assertRaises(RuntimeError):
                run_node(self.root, argv, "")

        runtime = self.root / "node"
        marker = self.parent / "started"
        runtime.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
        runtime.chmod(0o700)
        with patch.dict(os.environ, PATH=str(self.root)), self.assertRaises(RuntimeError):
            run_node(self.root, [self.cli.name], "")
        self.assertFalse(marker.exists())

    def test_unsupported_platform_cannot_run_cli(self):
        self.cli.write_text("require('node:fs').writeFileSync('leak', 'ran')")
        with patch("sys.platform", "unsupported"), self.assertRaises(RuntimeError):
            run_node(self.root, [self.cli.name], "")
        self.assertFalse((self.root / "leak").exists())

    def test_source_extensions_stdin_arguments_and_exit_status(self):
        self.require_sandbox()
        esm = self.root / "app.mjs"
        esm.write_text("""
import { readFileSync } from 'node:fs';
process.stdout.write(readFileSync(0, 'utf8'));
console.error(process.argv[2]);
process.exitCode = 7;
""")
        with patch.dict(os.environ, NODE_OPTIONS="--require=./nonexistent.cjs"):
            result = run_node(self.root, [esm.name, "--require"], "中文\n")
        self.assertEqual(result, {"exit": 7, "stdout": "中文\n", "stderr": "--require\n"})

        commonjs = self.root / "app.cjs"
        commonjs.write_text("console.log(require('node:path').basename(__filename))")
        result = run_node(self.root, [commonjs.name], "")
        self.assertEqual(result, {"exit": 0, "stdout": "app.cjs\n", "stderr": ""})

    def test_files_environment_and_network_are_isolated(self):
        self.require_sandbox()
        outside = self.parent / "private.txt"
        outside.write_text("fake secret")
        (self.root / "link").symlink_to(outside)
        self.cli.write_text("""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const net = require('node:net');
const path = require('node:path');
assert.equal(process.env.BENNY_TEST_TOKEN, undefined);
for (const file of [process.argv[2], 'link']) {
    assert.throws(() => fs.readFileSync(file));
    assert.throws(() => fs.appendFileSync(file, 'blocked'));
}
assert.throws(() => fs.appendFileSync('app.js', 'blocked'));
const scratch = path.join(process.env.TMPDIR, 'scratch.txt');
fs.writeFileSync(scratch, 'scratch');
assert.equal(fs.readFileSync(scratch, 'utf8'), 'scratch');
const socket = net.connect({host: '127.0.0.1', port: Number(process.argv[3])});
socket.setTimeout(700, () => socket.destroy(new Error('timeout')));
socket.on('connect', () => { throw new Error('host network was accessible'); });
socket.on('error', (error) => {
    if (process.platform === 'darwin') assert.match(error.code, /^(EPERM|EACCES)$/);
    console.log('isolated');
});
""")
        with socket.socket() as listener, patch.dict(os.environ, BENNY_TEST_TOKEN="secret"):
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            result = run_node(self.root, [self.cli.name, str(outside), str(listener.getsockname()[1])], "")
        self.assertEqual(result, {"exit": 0, "stdout": "isolated\n", "stderr": ""})
        self.assertEqual(outside.read_text(), "fake secret")

    def test_execution_limits(self):
        self.require_sandbox()
        self.cli.write_text("process.stdout.write('a'.repeat(1 << 20))")
        with self.assertRaisesRegex(RuntimeError, "output"):
            run_node(self.root, [self.cli.name], "")
        self.cli.write_text("setTimeout(() => {}, 15_000)")
        with self.assertRaisesRegex(RuntimeError, "timed out"):
            run_node(self.root, [self.cli.name], "", timeout=1)


if __name__ == "__main__":
    unittest.main()
