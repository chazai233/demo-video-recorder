// demo-video-recorder: shared helpers
// Xvfb virtual display + ffmpeg x11grab capture, smooth mouse/touch driving, and an action log for post-processing.
import { spawn, execSync } from 'child_process';
import fs from 'fs';

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** Per-segment action log (epoch ms timestamps). */
export class ActionLog {
  constructor() { this.events = []; }
  push(e) { const ev = { t: Date.now(), ...e }; this.events.push(ev); return ev; }
}

export function freeDisplay(start = 90) {
  for (let n = start; n < start + 200; n++) {
    if (!fs.existsSync('/tmp/.X11-unix/X' + n) && !fs.existsSync('/tmp/.X' + n + '-lock')) return ':' + n;
  }
  throw new Error('no free X display');
}

/** Start a private Xvfb on a free display; returns { display, stop }. */
export function startXvfb(w, h) {
  const display = freeDisplay();
  const p = spawn('Xvfb', [display, '-screen', '0', w + 'x' + h + 'x24', '-nolisten', 'tcp'], { stdio: 'ignore' });
  const n = display.slice(1);
  for (let i = 0; i < 100 && !fs.existsSync('/tmp/.X11-unix/X' + n); i++) execSync('sleep 0.1');
  execSync('sleep 0.5');
  return { display, stop: () => { try { p.kill('SIGTERM'); } catch {} } };
}

export function startCapture(display, w, h, out, fps = 60) {
  const ff = spawn('ffmpeg', ['-y', '-v', 'warning', '-f', 'x11grab', '-framerate', String(fps), '-video_size', w + 'x' + h, '-draw_mouse', '0',
    '-i', display, '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '10', '-pix_fmt', 'yuv444p', out], { stdio: ['pipe', 'inherit', 'inherit'] });
  return { stop: () => new Promise((res) => { ff.on('exit', res); ff.stdin.write('q'); }) };
}

/** Full-screen magenta flash; its disappearance in the video marks log time 'sync'. */
export async function syncFlash(page, log) {
  await page.evaluate(() => { const d = document.createElement('div'); d.id = '__dvr_sync'; d.style.cssText = 'position:fixed;inset:0;background:#ff00ff;z-index:2147483647'; document.documentElement.appendChild(d); });
  await sleep(400);
  await page.evaluate(() => new Promise((r) => { document.getElementById('__dvr_sync').remove(); requestAnimationFrame(() => requestAnimationFrame(r)); }));
  log.push({ type: 'sync' });
}

const easeInOut = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);

export class Driver {
  constructor(page, log, { touch = false } = {}) { this.page = page; this.log = log; this.x = 960; this.y = 640; this.touch = touch; }
  async moveTo(x, y, dur) {
    const x0 = this.x, y0 = this.y, dx = x - x0, dy = y - y0, dist = Math.hypot(dx, dy);
    if (dist < 2) return;
    dur = dur ?? Math.min(950, Math.max(420, 300 + dist * 0.42));
    // quadratic bezier with a gentle arc
    const bend = Math.min(80, dist * 0.12) * (dx > 0 ? 1 : -1);
    const cx = x0 + dx / 2 - (dy / (dist || 1)) * bend, cy = y0 + dy / 2 + (dx / (dist || 1)) * bend;
    const t0 = Date.now();
    this.log.push({ type: 'move', x0, y0, x, y, cx, cy, dur });
    for (;;) {
      const k = Math.min(1, (Date.now() - t0) / dur), e = easeInOut(k);
      const px = (1 - e) * (1 - e) * x0 + 2 * (1 - e) * e * cx + e * e * x, py = (1 - e) * (1 - e) * y0 + 2 * (1 - e) * e * cy + e * e * y;
      if (!this.touch) await this.page.mouse.move(px, py);
      if (k >= 1) break;
      await sleep(14);
    }
    this.x = x; this.y = y;
  }
  async box(loc) {
    await loc.waitFor({ state: 'visible', timeout: 15000 });
    await loc.scrollIntoViewIfNeeded().catch(() => {});
    const b = await loc.boundingBox();
    if (!b) throw new Error('no bounding box for ' + loc);
    return b;
  }
  async hover(loc, { ox = 0.5, oy = 0.5, dur } = {}) {
    const b = await this.box(loc);
    await this.moveTo(b.x + b.width * ox, b.y + b.height * oy, dur);
    return b;
  }
  async click(loc, { ox = 0.5, oy = 0.5, dur, pre = 120, post = 250, button = 'left', clicks = 1 } = {}) {
    await this.hover(loc, { ox, oy, dur });
    await sleep(pre);
    this.log.push({ type: 'click', x: this.x, y: this.y });
    if (this.touch) await this.page.touchscreen.tap(this.x, this.y);
    else { for (let c = 0; c < clicks; c++) { await this.page.mouse.down({ button }); await sleep(70); await this.page.mouse.up({ button }); } }
    await sleep(post);
  }
  async drag(loc, dx, dy, dur = 1100, target = null) {
    await this.hover(loc);
    await sleep(150);
    this.log.push({ type: 'down', x: this.x, y: this.y });
    await this.page.mouse.down();
    await sleep(120);
    if (target) { const b = await target.boundingBox(); if (b) { dx = b.x + b.width / 2 - this.x; dy = b.y + b.height / 2 - this.y; } }
    const x0 = this.x, y0 = this.y, t0 = Date.now();
    this.log.push({ type: 'move', x0, y0, x: x0 + dx, y: y0 + dy, cx: x0 + dx / 2, cy: y0 + dy / 2, dur });
    for (;;) {
      const k = Math.min(1, (Date.now() - t0) / dur), e = easeInOut(k);
      await this.page.mouse.move(x0 + dx * e, y0 + dy * e);
      if (k >= 1) break;
      await sleep(14);
    }
    this.x = x0 + dx; this.y = y0 + dy;
    await sleep(200);
    await this.page.mouse.up();
    this.log.push({ type: 'up', x: this.x, y: this.y });
  }
  async type(text, { min = 55, jitter = 45 } = {}) {
    this.log.push({ type: 'typing', on: true });
    for (const ch of text) { await this.page.keyboard.type(ch); await sleep(min + Math.random() * jitter); }
    this.log.push({ type: 'typing', on: false });
  }
  /** Finger swipe on mobile: scrolls with the wheel while a touch indicator is drawn in post. */
  async swipe(x, y, dx, dy, dur = 650) {
    this.log.push({ type: 'swipe', x0: x, y0: y, x: x + dx, y: y + dy, dur });
    const steps = Math.max(6, Math.round(dur / 50));
    for (let i = 0; i < steps; i++) { await this.page.mouse.move(x, y); await this.page.mouse.wheel(-dx / steps, -dy / steps); await sleep(dur / steps); }
    this.x = x + dx; this.y = y + dy;
  }
}

/** Camera directive for post-processing. rect in CSS px; zoom 1 = full frame; rect null = zoom out. */
export const cam = (log, rect, zoom = 1.7, dur = 900) => log.push({ type: 'cam', rect: rect ? { x: rect.x, y: rect.y, w: rect.width ?? rect.w, h: rect.height ?? rect.h } : null, zoom: rect ? zoom : 1, dur });
export const caption = (log, text) => log.push({ type: 'caption', text: text ?? null });

/** Build a Playwright locator from a target spec.
 *  string                      -> CSS selector (or "text=..." / "role=..." Playwright selector)
 *  { css, text, exact, role, name, placeholder, label, altText, title, testId,
 *    hasText, hasNotText, within: <target>, nth | first | last }  */
export function locate(root, t) {
  if (t == null) throw new Error('missing target');
  if (typeof t === 'string') return root.locator(t);
  let r = t.within ? locate(root, t.within) : root;
  let loc;
  if (t.testId) loc = r.getByTestId(t.testId);
  else if (t.role) loc = r.getByRole(t.role, t.name != null ? { name: t.name, exact: !!t.exact } : {});
  else if (t.placeholder != null) loc = r.getByPlaceholder(t.placeholder, { exact: !!t.exact });
  else if (t.label != null) loc = r.getByLabel(t.label, { exact: !!t.exact });
  else if (t.altText != null) loc = r.getByAltText(t.altText, { exact: !!t.exact });
  else if (t.title != null) loc = r.getByTitle(t.title, { exact: !!t.exact });
  else if (t.text != null) loc = r.getByText(t.text, { exact: !!t.exact });
  else loc = r.locator(t.css || '*');
  if (t.css && (t.role || t.text != null || t.placeholder != null || t.label != null || t.testId)) loc = loc.and(r.locator(t.css));
  if (t.hasText != null) loc = loc.filter({ hasText: t.hasText });
  if (t.hasNotText != null) loc = loc.filter({ hasNotText: t.hasNotText });
  if (t.nth != null) loc = loc.nth(t.nth);
  else if (t.last) loc = loc.last();
  else if (t.first) loc = loc.first();
  return loc;
}

export function unionRect(rs) {
  const x = Math.min(...rs.map((r) => r.x)), y = Math.min(...rs.map((r) => r.y));
  return { x, y, width: Math.max(...rs.map((r) => r.x + r.width)) - x, height: Math.max(...rs.map((r) => r.y + r.height)) - y };
}
