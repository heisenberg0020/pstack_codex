'use strict';

const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');

const runner = path.join(__dirname, '..', 'tools', 'benny_web.cjs');
const form = {
  files: {
    'index.html': `<!doctype html>
      <label>Quantity <input id="qty"></label>
      <button id="add">Add</button>
      <div id="result">0</div>
      <script src="scripts/app.js"></script>`,
    'scripts/app.js': `
      document.querySelector('#add').onclick = (event) => {
        if (!event.isTrusted) return;
        const qty = document.querySelector('#qty').value;
        document.querySelector('#result').textContent = qty * 2;
      };`,
  },
  entry: 'index.html',
  steps: [
    { op: 'fill', selector: '#qty', value: '3' },
    { op: 'click', selector: '#add' },
  ],
  observe: '#result',
};

function run(input) {
  const result = spawnSync(process.execPath, [runner], {
    input: JSON.stringify(input),
    encoding: 'utf8',
    timeout: 25000,
  });
  assert.ifError(result.error);
  return result;
}

test('fills and clicks in Chromium and saves a PNG and a WebM recording', () => {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'test-benny-web-'));
  try {
    const out = path.join(scratch, 'evidence');
    const recorded = run({ ...form, out });
    assert.equal(recorded.status, 0, recorded.stderr);
    assert.deepEqual(JSON.parse(recorded.stdout), { text: '6' });
    assert.deepEqual(fs.readdirSync(out).sort(), ['screenshot.png', 'video.webm']);
    const png = fs.readFileSync(path.join(out, 'screenshot.png'));
    const video = fs.readFileSync(path.join(out, 'video.webm'));
    assert.equal(png.subarray(0, 8).toString('hex'), '89504e470d0a1a0a');
    assert.equal(png.readUInt32BE(16), 960);
    assert.equal(png.readUInt32BE(20), 600);
    assert.equal(video.subarray(0, 4).toString('hex'), '1a45dfa3');
    assert.match(video.toString('latin1'), /V_VP[89]/);
    assert.ok(video.length > 1024);
    const replay = run({ ...form, out: null });
    assert.equal(replay.status, 0, replay.stderr);
    assert.equal(replay.stdout, recorded.stdout);
  } finally {
    fs.rmSync(scratch, { recursive: true, force: true });
  }
});

test('serves supplied resources and blocks network requests, workers, and sockets', () => {
  const result = run({
    files: {
      'index.html': `<!doctype html><output id="result" hidden></output>
        <script>
          async function check() {
            const checks = [
              fetch('/local.txt').then(res => res.text()),
              fetch('/missing.txt').then(() => 'unexpected', () => 'missing blocked'),
              fetch('/local.txt', { method: 'POST' }).then(() => 'unexpected', () => 'POST blocked'),
              fetch('https://outside.invalid/data').then(() => 'unexpected', () => 'outside blocked'),
              navigator.serviceWorker.register('/worker.js')
                .catch(() => undefined)
                .then(() => navigator.serviceWorker.getRegistrations())
                .then(registrations => registrations.length === 0 ? 'worker blocked' : 'unexpected'),
              new Promise(resolve => {
                const socket = new WebSocket('wss://benny.invalid/example');
                socket.onopen = () => resolve('unexpected');
                socket.onerror = () => resolve('socket blocked');
                socket.onclose = () => resolve('socket blocked');
              }),
              typeof RTCPeerConnection,
            ];
            const output = document.querySelector('#result');
            output.textContent = (await Promise.all(checks)).join(', ');
            output.hidden = false;
          }
          check();
        </script>`,
      'local.txt': 'served',
      'worker.js': "self.addEventListener('fetch', () => {});",
    },
    entry: 'index.html',
    steps: [],
    observe: '#result',
    out: null,
  });
  assert.equal(result.status, 0, result.stderr);
  assert.deepEqual(JSON.parse(result.stdout), {
    text: 'served, missing blocked, POST blocked, outside blocked, worker blocked, socket blocked, undefined',
  });
});

test('rejects script steps and paths outside the files map', () => {
  for (const input of [
    { ...form, steps: [{ op: 'eval', value: '123' }] },
    { ...form, files: { ...form.files, '../index.html': '<title>invalid</title>' } },
  ]) {
    const result = run(input);
    assert.equal(result.status, 1);
    assert.equal(result.stdout, '');
  }
});
