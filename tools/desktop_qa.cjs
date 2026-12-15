'use strict';

// Launch a trusted Electron application in a fresh profile, never the user's open window.
const fs = require('node:fs');
const path = require('node:path');
const { _electron } = require(process.env.BENNY_PLAYWRIGHT_MODULE || 'playwright');
const { spec, cwd, env, exe, args, out } = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const result = { actions: [], discoveries: [], skipped: [], findings: [], checks: Object.create(null) };
const captures = new Map();
const comparesState = spec.steps?.some(step => step.op === 'capture');
const file = name => path.join(out, name);
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
function source(url) {
  if (!url) return '';
  if (url.startsWith('file:')) {
    const relative = path.relative(cwd, require('node:url').fileURLToPath(url));
    return relative.startsWith('..') ? path.basename(relative) : relative;
  }
  return url.split(':')[0];
}
const seen = new Set();
function finding(kind, message) {
  const text = String(message).slice(0, 500);
  const key = kind + text;
  if (seen.has(key) || seen.size >= 50) return;
  seen.add(key);
  result.findings.push({ kind, message: text, step: result.actions.length });
}

async function observe(page) {
  await sleep(300);
  const alerts = page.locator('[role=alert]:visible, [data-qa-error]:visible');
  for (const text of await alerts.allInnerTexts()) if (text.trim()) finding('alert', text);
  const marker = spec.explore?.error_text;
  if (marker && (await page.locator('body').innerText()).includes(marker)) finding('error_text', marker);
  const pending = result.findings.filter(item => !item.image);
  if (pending.length) {
    const image = 'finding-' + result.findings.length + '.png';
    await page.screenshot({path:file(image)});
    for (const item of pending) item.image = image;
  }
}

async function readState(target, field) {
  await target.waitFor({state: field === 'text' ? 'visible' : 'attached'});
  const value = await target.evaluate((el, key) => {
    if (key === 'text') return el.innerText.trim();
    if (key === 'value' && !el.matches('input[type=password]')) return el.value;
    if (el instanceof HTMLMediaElement && (key === 'currentTime' || key === 'paused')) return el[key];
  }, field);
  if (!(typeof value === 'boolean' || Number.isFinite(value) ||
        (typeof value === 'string' && value.trim()))) throw Error('Missing state');
  return value;
}

async function advanced(target, prior, current) {
  const start = Number(current);
  if (!Number.isFinite(start) || !Number.isFinite(Number(prior.value))) throw Error('Expected numeric progress');
  if (start < Number(prior.value)) return false;
  for (let i = 0; i < 10; i++) {
    await sleep(200);
    const position = Number(await readState(target, prior.field));
    if (!Number.isFinite(position)) throw Error('Expected numeric progress');
    if (position !== start) return position > start;
  }
  return false;
}

async function step(page, action) {
  const { op, selector, label, value } = action;
  if (op === 'navigate') {
    for (const route of action[env.PSTACK_SIDE]) await step(page, {op:'click', selector:route});
    return;
  }
  let target = page.locator('css=' + selector);
  if (label) target = target.filter({ hasText:label });
  const record = { op, selector };
  result.actions.push(record);
  let valid;
  if (op === 'capture') {
    const field = action.field || 'text';
    captures.set(action.name, {field, value: await readState(target, field)});
  } else if (op === 'same' || op === 'advanced') {
    const prior = captures.get(action.name);
    const current = await readState(target, prior.field);
    valid = op === 'same' ? current === prior.value : await advanced(target, prior, current);
    if (!valid) finding(op, action.name);
  } else if (op === 'count') {
    await sleep(300);
    record.observed = await target.count();
    valid = record.observed === value;
    if (!valid) finding('count', selector + ': expected ' + value + ', got ' + record.observed);
  } else {
    await target.waitFor({state:'visible'});
    if (op === 'visible') valid = true;
    if (op === 'click') await target.click();
    if (op === 'press') await target.press(value);
    if (op === 'fill') await target.fill(value);
    if (op === 'text' || op === 'excludes') {
      if (op === 'excludes') {
        await target.filter({hasText:action.ready}).waitFor({state:'visible'});
      } else {
        try {
          await target.filter({hasText:value}).waitFor({state:'visible'});
        } catch (error) {
          if (error.name !== 'TimeoutError') throw error;
          await target.waitFor({state:'visible'});
        }
      }
      await sleep(300);
      const text = (await target.innerText()).trim();
      if (!comparesState) record.observed = text.slice(0, 600);
      valid = op === 'text' ? text === value : text.includes(action.ready) && !text.includes(value);
      if (!valid) finding(op, selector + ' / ' + value);
    }
  }
  if (action.check) result.checks[action.check] = valid;
  await observe(page);
}

// Re-read controls after each transition so a newly opened view can be explored too.
async function explore(page, {scope, limit}) {
  const used = new Set();
  const deny = /\b(delete|reset|clear|remove|destroy|send|publish|sign|log|pay|exit|quit|submit|buy|purchase|upload|download|save|install|share|open external)\b|删除|重置|清空|移除|支付|退出|登录|注销|上传|购买|发送|提交|下载|保存|安装|发布|分享|外部/i;
  const controls = page.locator('css=' + scope);
  for (let i = 0; i <= limit; i++) {
    const options = await controls.evaluateAll(nodes => nodes.slice(0, 200).map((n, index) => {
      if (!n.matches('button,[role=button],[role=tab]') || n.closest('a,form,[inert],[aria-disabled=true]') ||
          n.matches(':disabled,[form],[type=submit],[type=reset]') || !n.getClientRects().length ||
          getComputedStyle(n).visibility !== 'visible') return null;
      const label = (n.innerText || n.getAttribute('aria-label') || n.title || '').trim();
      return {index, label, id:n.id, hint:[n.id, n.title, n.getAttribute('aria-label')].join(' ')};
    }).filter(Boolean));
    let next;
    for (const option of options) {
      const key = JSON.stringify([option.id, option.label]);
      if (used.has(key)) continue;
      used.add(key);
      if (!option.label || option.label.length > 120 || deny.test((option.label+' '+option.hint).replace(/[_-]/g, ' '))) {
        result.skipped.push(option.label.slice(0,120));
        continue;
      }
      next = option;
      break;
    }
    if (!next) break;
    if (i === limit) { result.truncated = true; break; }
    const button = await controls.nth(next.index).elementHandle();
    if (!button || !(await button.evaluate((n, expected) =>
      n.id === expected.id && (n.innerText || n.getAttribute('aria-label') || n.title || '').trim() === expected.label, next))) {
      throw Error('Control changed during exploration');
    }
    result.discoveries.push(next.label);
    result.actions.push({op:'explore', label:next.label});
    await button.click();
    await observe(page);
  }
  if (!result.discoveries.length && !spec.steps?.length) throw Error('No eligible controls discovered');
}

async function run() {
  const launcher = await _electron.launch({
    executablePath:exe, cwd, args:['--mute-audio', ...args], env, timeout:25000,
    recordVideo:{dir:out, size:{width:1120, height:720}}
  });
  let page, video;
  try {
    const context = launcher.context();
    context.on('weberror', e => finding('exception', e.error().message));
    context.on('console', m => {
      if (m.type() === 'error' && !m.text().startsWith('Failed to load resource: net::')) {
        finding('console', source(m.location().url) + ' ' + m.text());
      }
    });
    context.on('requestfailed', req => {
      const reason = req.failure()?.errorText;
      if (reason !== 'net::ERR_ABORTED') finding('resource', source(req.url()) + ' ' + reason);
    });
    context.on('response', response => {
      if (response.status() >= 400) finding('http', source(response.url()) + ' HTTP ' + response.status());
    });
    context.on('dialog', d => d.dismiss().catch(() => {}));
    page = await launcher.firstWindow({timeout:18000});
    page.setDefaultTimeout(10000);
    video = page.video();
    page.on('crash', () => finding('crash', 'Renderer crashed'));
    const profiles = await launcher.evaluate(({app}) => ['userData','sessionData'].map(k => app.getPath(k)));
    if (profiles.some(p => p !== env.PSTACK_PROFILE && !p.startsWith(env.PSTACK_PROFILE + path.sep))) {
      throw Error('App changed the expected profile location');
    }
    await page.waitForLoadState('domcontentloaded');
    try {
      for (const action of spec.steps || []) await step(page, action);
      if (spec.explore) {
        await page.screenshot({path:file('before-exploration.png')});
        await explore(page, spec.explore);
      }
    } catch (error) {
      finding('interaction', comparesState ? 'Step incomplete: ' + result.actions.length : error.message);
    }
    if (!page.isClosed()) {
      await observe(page);
      await page.screenshot({path:file('screenshot.png')});
    }
  } finally {
    await launcher.close();
  }
  if (!video) throw Error('Electron recording unavailable');
  await video.saveAs(file('video.webm'));
  await video.delete();
  fs.writeFileSync(file('desktop.json'), JSON.stringify(result,null,2));
  process.exitCode = result.findings.length ? 1 : 0;
}

run().catch(error => { console.error(error); process.exitCode = 2; });
