'use strict';

// Invoked by project_qa.py after validating an operator-supplied plan.
const fs = require('node:fs');
const path = require('node:path');
const { origin, spec, out } = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const result = { steps: [], page_errors: [], blocked: [] };

async function exercise(context, page) {
  let exploring = false;
  page.setDefaultTimeout(5000);
  page.on('pageerror', error => result.page_errors.push(error.message));
  await context.routeWebSocket('**/*', socket => socket.close({ code: 1008 }));
  await context.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin || url.username || url.password) {
      result.blocked.push(url.origin);
      return route.abort('blockedbyclient');
    }
    if (exploring && !['GET','HEAD'].includes(route.request().method())) {
      result.blocked.push('non-read method in exploration');
      return route.abort('blockedbyclient');
    }
    try {
      // Never let Chromium follow a redirect. Playwright may only call
      // the route handler for the first request in a redirect chain.
      const response = await route.fetch({ maxRedirects: 0, timeout: 10000 });
      const location = response.headers().location;
      if (exploring && response.status() >= 400) {
        result.http_errors.push({ status: response.status(), path: url.pathname });
      }
      if (response.status() >= 300 && response.status() < 400 && location !== undefined) {
        result.blocked.push('redirect');
        return route.abort('blockedbyclient');
      }
      return await route.fulfill({ response });
    } catch (err) {
      result.page_errors.push(err.message);
      await route.abort().catch(() => {});
    }
  });
  const start = performance.now();
  if (spec.steps?.length) {
    await scripted(page);
  }
  if (spec.explore) {
    exploring = true;
    result.http_errors = [];
    await explore(page, spec.explore);
  }
  result.journey_ms = performance.now() - start;
  if (result.journey_ms > spec.max_ms) throw Error('Browser journey exceeded ' + spec.max_ms + ' ms');
}

async function scripted(page) {
  const start = performance.now();
  const response = await page.goto(origin + spec.path, { timeout: 15000, waitUntil: 'load' });
  result.load_ms = performance.now() - start;
  if (!response || !response.ok()) throw Error('Unsuccessful page load');
  for (const { op, selector, value } of spec.steps) {
    const item = { op, selector };
    result.steps.push(item);
    const target = page.locator('css=' + selector);
    const t = performance.now();
    if (op === 'fill') await target.fill(value);
    if (op === 'click') await target.click();
    if (op === 'text') {
      await target.waitFor({ state: 'visible' });
      await page.waitForFunction(([css, expected]) =>
        document.querySelector(css)?.innerText?.trim() === expected, [selector, value]);
      item.text = (await target.innerText()).trim();
      if (item.text !== value || !(await target.isVisible())) throw Error('Text changed or disappeared');
    }
    item.elapsed_ms = performance.now() - t;
  }
}

// Replay each branch from its original URL. No previous click is a prerequisite.
async function explore(page, policy) {
  const queue = [{ path: spec.path, depth: 0 }];
  const seen = new Set([spec.path]);
  const visits = result.visits = [];
  const findings = result.findings = [];
  result.skipped_sensitive = 0;
  // Only a precaution. An isolated fixture and trusted application remain required.
  const unsafe = /\b(delete|reset|log\s*out|sign\s*out|submit|pay|purchase|remove|drop|clear|erase|post|publish|send|revoke|unsubscribe|transfer|opt\s*out|shutdown|destroy|checkout)\b|删除|重置|登出|退出|注销|提交|支付|付款|购买|移除|清[空除]|发布|发送|撤销|退订|转账|关机|销毁|结算/i;
  function skip(label) {
    if (!unsafe.test(label.replace(/[_-]/g, ' '))) return false;
    result.skipped_sensitive++;
    return true;
  }
  const buttons = 'button:not([disabled]):not([type=submit]):not([type=reset]):not([form])';
  let truncated = false;
  function enqueue(key, action) {
    if (seen.has(key)) return;
    if (queue.length + visits.length >= policy.limit) { truncated = true; return; }
    seen.add(key);
    queue.push(action);
  }
  page.on('dialog', d => d.dismiss().catch(() => {}));
  page.on('console', msg => {
    if (msg.type() === 'error') result.page_errors.push('Console: ' + msg.text().slice(0, 200));
  });
  while (queue.length) {
    const current = queue.shift();
    const js = result.page_errors.length;
    const http = result.http_errors.length;
    const blocked = result.blocked.length;
    const issues = [];
    visits.push(current);
    try {
      const response = await page.goto(origin + current.path, { timeout: 8000, waitUntil: 'load' });
      if (!response) issues.push('No document response');
      if (current.button) {
        const button = page.locator(buttons).nth(current.button.index);
        if (!await button.evaluate((b, label) => !b.form && b.innerText.trim() === label,
          current.button.text)) throw Error('Button changed');
        await button.click({timeout: 2500});
      }
      await page.waitForLoadState('networkidle', { timeout: 4000 });
      if (new URL(page.url()).origin !== origin) throw Error('Off-origin navigation');
      const alerts = await page.locator('[role=alert]:visible,[data-qa-error]:visible').allInnerTexts();
      for (const alert of alerts.slice(0, 3)) {
        if (alert.trim()) issues.push('Visible alert: ' + alert.trim().slice(0, 200));
      }
      if (policy.capture_text || policy.error_text) {
        const visible = await page.locator('body').innerText();
        if (policy.capture_text) current.visible_text = visible.slice(0, 1024);
        if (policy.error_text && visible.includes(policy.error_text)) {
          issues.push('Visible error: ' + policy.error_text);
        }
      }
      if (current.depth < policy.depth) {
        const depth = current.depth + 1;
        const links = await page.locator('a[href]:visible').evaluateAll(
          els => els.filter(a => !a.hasAttribute('download')).map(a =>
            [a.href, [a.innerText, a.ariaLabel, a.title].join(' ')]));
        for (const [href, label] of links) {
          const u = new URL(href);
          if (u.protocol !== 'http:' || u.origin !== origin || u.username || u.password ||
              u.search || u.pathname.startsWith('//') || u.href.length > 1024) continue;
          const path = u.pathname + u.hash;
          if (skip(label + ' ' + decodeURIComponent(path))) continue;
          enqueue(path, {path, depth});
        }
        if (policy.buttons && !current.button) {
          const candidates = await page.locator(buttons).evaluateAll(els =>
            els.map((b, index) => ({index, text: b.innerText.trim(), label: [b.ariaLabel,b.title].join(' '),
              eligible: !b.form && b.getClientRects().length})));
          for (const {index, text, label, eligible} of candidates) {
            if (eligible && text && text.length <= 120 && !skip(text + ' ' + label)) enqueue(current.path + ':button:' + index,
              {path: current.path, depth, button: {index, text}});
          }
        }
      }
    } catch (err) {
      issues.push(err.message.slice(0, 320));
    }
    issues.push(...result.page_errors.slice(js).map(e => 'JS: ' + e.slice(0, 200)),
      ...result.http_errors.slice(http).map(e => 'HTTP ' + e.status + ' ' + e.path),
      ...result.blocked.slice(blocked).map(e => 'Blocked: ' + e));
    if (issues.length) {
      const screenshot = 'finding-' + visits.length + '.png';
      await page.screenshot({path: path.join(out, screenshot), timeout: 5000});
      findings.push({ ...current, issues, screenshot });
    }
  }
  result.truncated = truncated;
  if (findings.length) throw Error('Exploration failed at ' + findings[0].path + ': ' + findings[0].issues[0]);
}

async function run() {
  const { chromium } = require(process.env.BENNY_PLAYWRIGHT_MODULE || 'playwright');
  const browser = await chromium.launch({
    headless: true, chromiumSandbox: true, timeout: 15000,
    args: ['--disable-quic', '--dns-prefetch-disable', '--no-proxy-server',
           '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
           '--force-webrtc-ip-handling-policy=disable_non_proxied_udp'],
  });
  try {
    const viewport = { width: 1024, height: 720 };
    const context = await browser.newContext({
      viewport, acceptDownloads: false, serviceWorkers: 'block',
      recordVideo: { dir: process.env.TMPDIR, size: viewport },
    });
    const page = await context.newPage();
    const video = page.video();
    try {
      await exercise(context, page);
    } catch (error) {
      result.error = error.message;
    } finally {
      try {
        await page.screenshot({ path: path.join(out, 'screenshot.png'), timeout: 5000 });
      } finally {
        await context.close();
        await video.saveAs(path.join(out, 'video.webm'));
      }
    }
    if (result.blocked.length || result.page_errors.length) result.error ||= 'Page error or off-origin request';
    if (result.error) process.exitCode = 1;
  } finally {
    await browser.close();
  }
}

run().catch(error => {
  result.error = error.message;
  process.exitCode = 2;
}).finally(() => {
  fs.writeFileSync(path.join(out, 'browser.json'), JSON.stringify(result, null, 2) + '\n');
});
