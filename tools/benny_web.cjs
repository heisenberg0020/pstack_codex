'use strict';

const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const ORIGIN = 'https://benny.invalid';
const VIEWPORT = { width: 960, height: 600 };
const MIME_TYPES = new Map([
  ['.html', 'text/html'],
  ['.htm', 'text/html'],
  ['.css', 'text/css'],
  ['.js', 'text/javascript'],
  ['.mjs', 'text/javascript'],
  ['.json', 'application/json'],
  ['.svg', 'image/svg+xml'],
  ['.txt', 'text/plain'],
]);
const CONTENT_POLICY = [
  "default-src 'none'",
  "script-src 'self' 'unsafe-inline'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data:",
  "font-src 'self' data:",
  "media-src 'self' data:",
  "connect-src 'self'",
  "worker-src 'none'",
  "base-uri 'none'",
  "form-action 'none'",
  "sandbox allow-scripts allow-same-origin",
].join('; ');

function validate(input) {
  if (!input || typeof input !== 'object' || !input.files ||
      typeof input.files !== 'object' || Array.isArray(input.files)) {
    throw new Error('Expected an object with a files map');
  }
  const files = new Map();
  for (const [name, body] of Object.entries(input.files)) {
    const parts = name.split('/');
    const type = MIME_TYPES.get(path.extname(name).toLowerCase());
    if (!type || typeof body !== 'string' ||
        parts.some(part => !/^[\w.-]+$/.test(part) || part === '.' || part === '..')) {
      throw new Error('Expected relative paths to supported text assets');
    }
    files.set('/' + name, { body, contentType: type + '; charset=utf-8' });
  }
  const { entry, steps, observe, out = null } = input;
  if (typeof entry !== 'string' || !files.get('/' + entry)?.contentType.startsWith('text/html;')) {
    throw new Error('Expected entry to name an HTML file in files');
  }
  if (typeof observe !== 'string' || !observe.trim() || !Array.isArray(steps)) {
    throw new Error('Expected a CSS observation selector and a steps array');
  }
  for (const step of steps) {
    if (!step || !['click', 'fill'].includes(step.op) ||
        typeof step.selector !== 'string' || !step.selector.trim() ||
        (step.op === 'fill' && typeof step.value !== 'string')) {
      throw new Error('Expected click or fill steps with CSS selectors and a string for fill');
    }
  }
  if (out !== null && (typeof out !== 'string' || !path.isAbsolute(out))) {
    throw new Error('Expected an absolute path to a new output directory or null');
  }
  return { files, entry, steps, observe, out };
}

async function run({ files, entry, steps, observe, out }) {
  let chromium;
  try {
    ({ chromium } = require(process.env.BENNY_PLAYWRIGHT_MODULE || 'playwright'));
  } catch (error) {
    throw new Error('Could not load Playwright. Install it locally, set NODE_PATH, or set BENNY_PLAYWRIGHT_MODULE to a local driver path.', { cause: error });
  }
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'benny-web-'));
  let browser;
  try {
    browser = await chromium.launch({
      headless: true,
      chromiumSandbox: true,
      args: [
        '--host-resolver-rules=MAP * ~NOTFOUND',
        '--disable-quic',
        '--dns-prefetch-disable',
        '--force-webrtc-ip-handling-policy=disable_non_proxied_udp',
        '--no-proxy-server',
      ],
      env: { HOME: scratch, TMPDIR: scratch, LANG: 'en_US.UTF-8' },
      timeout: 10000,
    });
    const context = await browser.newContext({
      viewport: VIEWPORT,
      offline: true,
      serviceWorkers: 'block',
      acceptDownloads: false,
      recordVideo: out === null ? undefined : { dir: scratch, size: VIEWPORT },
    });
    let video;
    let result;
    try {
      await context.route('**/*', route => {
        const request = route.request();
        const url = new URL(request.url());
        const asset = files.get(url.pathname);
        if (request.method() !== 'GET' || url.origin !== ORIGIN || !asset) {
          return route.abort('blockedbyclient');
        }
        return route.fulfill({
          ...asset,
          headers: {
            'content-security-policy': CONTENT_POLICY,
            'x-content-type-options': 'nosniff',
          },
        });
      });
      await context.routeWebSocket('**/*', socket => socket.close({ code: 1008 }));
      await context.addInitScript(() => {
        for (const name of ['RTCPeerConnection', 'webkitRTCPeerConnection']) {
          Object.defineProperty(globalThis, name, { value: undefined });
        }
      });
      const page = await context.newPage();
      page.setDefaultTimeout(2500);
      video = page.video();
      await page.goto(`${ORIGIN}/${entry}`, { waitUntil: 'load', timeout: 5000 });
      await page.waitForTimeout(300);
      for (const step of steps) {
        const target = page.locator('css=' + step.selector);
        if (step.op === 'click') await target.click();
        else await target.fill(step.value);
        await page.waitForTimeout(250);
      }
      const target = page.locator('css=' + observe);
      await target.waitFor({ state: 'visible' });
      result = { text: await target.innerText() };
      if (video) {
        await page.screenshot({ path: path.join(scratch, 'screenshot.png'), timeout: 3000 });
        await page.waitForTimeout(350);
      }
    } finally {
      await context.close();
    }
    if (video) {
      const videoPath = await video.path();
      fs.mkdirSync(out, { mode: 0o700 });
      fs.copyFileSync(path.join(scratch, 'screenshot.png'), path.join(out, 'screenshot.png'), fs.constants.COPYFILE_EXCL);
      fs.copyFileSync(videoPath, path.join(out, 'video.webm'), fs.constants.COPYFILE_EXCL);
    }
    return result;
  } finally {
    try {
      if (browser) await browser.close();
    } finally {
      fs.rmSync(scratch, { recursive: true, force: true });
    }
  }
}

async function main() {
  const input = validate(JSON.parse(fs.readFileSync(0, 'utf8')));
  const result = await run(input);
  process.stdout.write(JSON.stringify(result) + '\n');
}

main().catch(error => {
  process.stderr.write('Benny web: ' + error.message + '\n');
  process.exitCode = 1;
});
