#!/usr/bin/env node
// demo-video-recorder: record one segment (desktop or mobile) of a scenario.
// Usage: node record.mjs <scenario.json> <segmentIndex> <workDir>
// Writes <workDir>/raw_<id>.mp4 and <workDir>/log_<id>.json (+ scenes_<id>.json with scene markers).
import { chromium } from 'playwright';
import os from 'os';
import fs from 'fs';
import path from 'path';
import { execSync } from 'child_process';
import { ActionLog, sleep, startXvfb, startCapture, syncFlash, Driver, cam, caption, locate, unionRect } from './lib.mjs';

const [scenarioPath, segIdxStr, workDir] = process.argv.slice(2);
if (!scenarioPath || !workDir) { console.error('usage: node record.mjs <scenario.json> <segmentIndex> <workDir>'); process.exit(2); }
const scenarioDir = process.env.DVR_SCENARIO_DIR || path.dirname(path.resolve(scenarioPath));
const scenario = JSON.parse(stripComments(fs.readFileSync(scenarioPath, 'utf8')));
const seg = scenario.segments[Number(segIdxStr || 0)];
const id = seg.id || (Number(segIdxStr || 0) === 0 ? 'desktop' : 'seg' + segIdxStr);
const device = seg.device || 'desktop';
const mobile = device === 'mobile';
fs.mkdirSync(workDir, { recursive: true });

function stripComments(s) { // allow // and /* */ comments outside strings
  let out = '', i = 0, inStr = false;
  while (i < s.length) {
    const c = s[i], n = s[i + 1];
    if (inStr) { out += c; if (c === '\\') { out += n; i++; } else if (c === '"') inStr = false; i++; continue; }
    if (c === '"') { inStr = true; out += c; i++; continue; }
    if (c === '/' && n === '/') { while (i < s.length && s[i] !== '\n') i++; continue; }
    if (c === '/' && n === '*') { i += 2; while (i < s.length && !(s[i] === '*' && s[i + 1] === '/')) i++; i += 2; continue; }
    out += c; i++;
  }
  return out;
}

/** Expand ${VAR} / ${VAR:-default} from the environment (keeps passwords out of the scenario file). */
function expandEnv(v) {
  if (typeof v === 'string') return v.replace(/\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}/g, (m, k, d) => {
    if (process.env[k] != null && process.env[k] !== '') return process.env[k];
    if (d != null) return d;
    throw new Error('environment variable ' + k + ' is not set (used in scenario)');
  });
  if (Array.isArray(v)) return v.map(expandEnv);
  if (v && typeof v === 'object') { const o = {}; for (const k of Object.keys(v)) o[k] = expandEnv(v[k]); return o; }
  return v;
}

const baseUrl = expandEnv(seg.url ?? scenario.url ?? '');
function resolveUrl(u) {
  u = expandEnv(u ?? '');
  if (/^(https?|file|data|about):/.test(u)) return u;
  if (u.startsWith('/') && fs.existsSync(path.join(scenarioDir, u)) === false && !baseUrl) return u;
  if (baseUrl) { try { return new URL(u, baseUrl.endsWith('/') || /\.[a-z0-9]+$/i.test(baseUrl) ? baseUrl : baseUrl + '/').href; } catch {} }
  const p = path.resolve(scenarioDir, u);
  if (fs.existsSync(p)) return 'file://' + p;
  return u;
}

// ---------------------------------------------------------------- viewport
const vp = seg.viewport || {};
const W = vp.width ?? (mobile ? 430 : 1920);
const H = vp.height ?? (mobile ? 932 : 1080);
const DPR = vp.dpr ?? (mobile ? 2 : 1.3333333);
const capW = Math.round(W * DPR), capH = Math.round(H * DPR);
// Chrome windows cannot be narrower than ~500 DIP; mobile captures only the top-left emulated viewport.
const screenW = mobile ? Math.max(500, W) * DPR : capW;
const xvfb = startXvfb(Math.ceil(screenW), capH);
process.env.DISPLAY = xvfb.display;

const launchOpts = {
  headless: false,
  args: ['--window-position=0,0', '--window-size=' + (mobile ? Math.max(500, W) : W) + ',' + H, '--force-device-scale-factor=' + DPR,
    '--hide-scrollbars', '--no-first-run', '--no-default-browser-check', '--disable-features=Translate', '--disable-infobars', ...(seg.browserArgs || [])],
  ignoreDefaultArgs: ['--enable-automation'],
};
// Dedicated profile with translation turned off, so Chrome's translate bubble never covers the page.
const profileDir = seg.profileDir || path.join(os.tmpdir(), 'demo-video-recorder-profile');
fs.mkdirSync(path.join(profileDir, 'Default'), { recursive: true });
const prefsPath = path.join(profileDir, 'Default', 'Preferences');
let prefs = {};
try { prefs = JSON.parse(fs.readFileSync(prefsPath, 'utf8')); } catch {}
prefs.translate = { enabled: false };
prefs.translate_blocked_languages = ['zh-CN', 'zh', 'en'];
fs.writeFileSync(prefsPath, JSON.stringify(prefs));
const ctxExtra = { locale: seg.locale ?? scenario.locale ?? 'zh-CN' };
launchOpts.args.push('--lang=' + (seg.browserLang ?? scenario.browserLang ?? 'zh-CN'), '--disable-translate');

function ctxOptsBase() {
  const o = { locale: seg.locale ?? scenario.locale ?? 'zh-CN', timezoneId: seg.timezone ?? scenario.timezone ?? 'Asia/Shanghai',
    ...(seg.colorScheme ? { colorScheme: seg.colorScheme } : {}) };
  if (mobile) Object.assign(o, { viewport: { width: W, height: H }, deviceScaleFactor: DPR, isMobile: true, hasTouch: true,
    userAgent: seg.userAgent || 'Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36' });
  else Object.assign(o, { viewport: null });
  return o;
}
let ctx = null, launchErr = null;
const tries = seg.browserChannel || scenario.browserChannel ? [{ channel: seg.browserChannel || scenario.browserChannel }] : [{ channel: 'chromium' }, {}, { channel: 'chrome' }];
for (const t of tries) {
  try { ctx = await chromium.launchPersistentContext(profileDir, { ...launchOpts, ...t, ...ctxOptsBase() }); break; } catch (e) { launchErr = e; }
}
if (!ctx) throw launchErr;
for (const p of ctx.pages().slice(1)) await p.close();
const page = ctx.pages()[0] || await ctx.newPage();
const cdp = await ctx.newCDPSession(page);
const { windowId } = await cdp.send('Browser.getWindowForTarget');
await cdp.send('Browser.setWindowBounds', { windowId, bounds: { windowState: 'fullscreen' } });
await sleep(500);

const log = new ActionLog();
const scenes = [];
let recording = false;

// ---------------------------------------------------------------- steps
async function cameraFor(spec) {
  if (spec == null || spec === 'out' || spec.reset) { cam(log, null, 1, spec?.dur ?? 900); return; }
  let rect = null;
  if (spec.rect) rect = { x: spec.rect[0] ?? spec.rect.x, y: spec.rect[1] ?? spec.rect.y, width: spec.rect[2] ?? spec.rect.width ?? spec.rect.w, height: spec.rect[3] ?? spec.rect.height ?? spec.rect.h };
  else {
    const targets = spec.union ? spec.union : spec.target != null ? [spec.target] : [];
    if (!targets.length) throw new Error('camera needs target, union or rect: ' + JSON.stringify(spec));
    const boxes = [];
    for (const t of targets) boxes.push(await new Driver(page, log).box(locate(page, t)));
    rect = unionRect(boxes);
    let [l, t_, r, b] = [0, 0, 0, 0];
    const p = spec.padding ?? (mobile ? 40 : 80);
    if (typeof p === 'number') l = t_ = r = b = p;
    else if (Array.isArray(p)) [t_, r, b, l] = p.length === 2 ? [p[0], p[1], p[0], p[1]] : p;
    else ({ left: l = 0, top: t_ = 0, right: r = 0, bottom: b = 0 } = p);
    rect = { x: rect.x - l, y: rect.y - t_, width: rect.width + l + r, height: rect.height + t_ + b };
  }
  cam(log, rect, spec.zoom ?? (mobile ? 1.3 : 1.6), spec.dur ?? 900);
}

async function runStep(s, d) {
  if (typeof s === 'string') s = { do: s };
  if (s.caption !== undefined && recording) caption(log, s.caption);
  if (s.scene && recording) scenes.push({ id: s.scene, t: Date.now(), segment: id });
  if (s.camera !== undefined && recording) await cameraFor(s.camera);
  const act = s.do || 'noop';
  const loc = () => locate(page, s.target);
  switch (act) {
    case 'noop': break;
    case 'goto': await page.goto(resolveUrl(s.url ?? ''), { waitUntil: s.waitUntil || 'load' }); break;
    case 'wait': await sleep(s.ms ?? 1000); break;
    case 'waitFor': await loc().waitFor({ state: s.state || 'visible', timeout: s.timeout ?? 15000 }); break;
    case 'waitForURL': await page.waitForURL(s.pattern.startsWith('/') && s.pattern.endsWith('/') ? new RegExp(s.pattern.slice(1, -1)) : s.pattern, { timeout: s.timeout ?? 15000 }); break;
    case 'waitForText': await page.getByText(s.text, { exact: !!s.exact }).first().waitFor({ timeout: s.timeout ?? 15000 }); break;
    case 'click':
      if (recording && s.move !== false) await d.click(loc(), s);
      else { await loc().click(); await sleep(s.post ?? 250); }
      break;
    case 'hover': if (recording) await d.hover(loc(), s); else await loc().hover(); await sleep(s.post ?? 200); break;
    case 'moveTo': await d.moveTo(s.x, s.y, s.dur); break;
    case 'fill': await loc().fill(expandEnv(s.value ?? s.text ?? '')); break;           // instant, for setup
    case 'type': {                                                                       // human-like typing
      if (s.target != null) { if (recording) await d.click(loc(), { post: 120 }); else await loc().click(); }
      if (s.clear) { await page.keyboard.press('ControlOrMeta+A'); await page.keyboard.press('Backspace'); }
      const text = expandEnv(s.text ?? s.value ?? '');
      if (recording) await d.type(text, s); else await page.keyboard.type(text);
      await sleep(s.post ?? 150); break;
    }
    case 'press': await page.keyboard.press(s.key); await sleep(s.post ?? 200); break;
    case 'select': await loc().selectOption(s.value); await sleep(s.post ?? 200); break;
    case 'check': await loc().check(); break;
    case 'drag': {
      const to = s.to != null ? locate(page, s.to) : null;
      if (recording) await d.drag(loc(), s.dx ?? 0, s.dy ?? 0, s.dur ?? 1100, to);
      else if (to) await loc().dragTo(to);
      await sleep(s.post ?? 300); break;
    }
    case 'swipe': {
      let x = s.x, y = s.y;
      if (s.target != null) { const b = await d.box(loc()); x = b.x + b.width * (s.ox ?? 0.5); y = b.y + b.height * (s.oy ?? 0.7); }
      x ??= W / 2; y ??= H * 0.7;
      const times = s.times ?? 1;
      for (let k = 0; k < times; k++) {
        if (recording) await d.swipe(x, y, s.dx ?? 0, s.dy ?? -120, s.dur ?? 650);
        else { await page.mouse.move(x, y); await page.mouse.wheel(-(s.dx ?? 0), -(s.dy ?? -120)); }
        await sleep(s.gap ?? 350);
      }
      break;
    }
    case 'scroll': await page.mouse.wheel(s.dx ?? 0, s.dy ?? 300); await sleep(s.post ?? 400); break;
    case 'camera': if (recording) await cameraFor(s); break;
    case 'caption': if (recording) caption(log, s.text ?? null); break;
    case 'scene': break; // handled above
    case 'screenshot': await page.screenshot({ path: path.join(workDir, s.path || ('shot_' + id + '.png')) }); break;
    case 'eval': await page.evaluate(s.script); break;
    case 'shell': execSync(expandEnv(s.cmd), { cwd: scenarioDir, stdio: 'inherit' }); break;
    default: throw new Error('unknown action: ' + act);
  }
  if (s.cameraAfter !== undefined && recording) await cameraFor(s.cameraAfter);
  if (s.captionAfter !== undefined && recording) caption(log, s.captionAfter);
}

// ---------------------------------------------------------------- run
let cap = null;
const d = new Driver(page, log, { touch: mobile });
let failed = false;
try {
  if (seg.setup) execSync(expandEnv(seg.setup), { cwd: scenarioDir, stdio: 'inherit' });
  const startUrl = seg.startUrl ?? seg.url ?? scenario.url;
  if (startUrl && !(seg.before || []).some((s) => s.do === 'goto')) await page.goto(resolveUrl(startUrl));
  for (const s of seg.before || []) await runStep(s, d);   // not recorded (login, dismissing banners, ...)
  const c0 = seg.cursor || (mobile ? [W * 0.7, H * 0.75] : [W * 0.62, H * 0.70]);
  if (!mobile) await page.mouse.move(c0[0], c0[1]);
  await sleep(seg.settleMs ?? 1500);
  if (seg.viewportCheck !== false) console.log(id, 'viewport', await page.evaluate(() => [innerWidth, innerHeight, devicePixelRatio]));

  cap = startCapture(xvfb.display, capW, capH, path.join(workDir, 'raw_' + id + '.mp4'));
  await sleep(700);
  await syncFlash(page, log);
  recording = true;
  d.x = c0[0]; d.y = c0[1];
  for (const s of seg.steps || []) await runStep(s, d);
  if (seg.tailMs) await sleep(seg.tailMs);
} catch (e) {
  failed = true;
  console.error('SCENARIO ERROR in segment ' + id + ':', e);
  await page.screenshot({ path: path.join(workDir, 'error_' + id + '.png') }).catch(() => {});
} finally {
  log.push({ type: 'end' });
  if (cap) await cap.stop();
  fs.writeFileSync(path.join(workDir, 'log_' + id + '.json'), JSON.stringify({ id, device, css: [W, H], px: [capW, capH], events: log.events }, null, 1));
  fs.writeFileSync(path.join(workDir, 'scenes_' + id + '.json'), JSON.stringify(scenes, null, 1));
  await ctx.close();
  xvfb.stop();
}
process.exit(failed ? 1 : 0);
