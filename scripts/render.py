#!/usr/bin/env python3
"""demo-video-recorder: Screen-Studio-style post-processing of one recorded segment.

  python3 render.py --work WORK --id desktop --device desktop|mobile --out WORK/seg_desktop.mp4 [--style style.json]

Desktop: 1920x1080 window with rounded corners + shadow on a gradient background, camera zoom/pan from the
action log, smooth cursor + click ripples drawn in post, caption pills at the bottom.
Mobile: phone frame centred on the same background, camera moves, touch indicators, captions on the left.
Also writes WORK/scenes_<id>.json with scene marker times in segment video time."""
import json, math, subprocess, sys, os, argparse
import numpy as np, cv2
from PIL import Image, ImageDraw, ImageFont, ImageFilter
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sync import find_sync

ap = argparse.ArgumentParser()
ap.add_argument('--work', required=True)
ap.add_argument('--id', required=True)
ap.add_argument('--device', default='desktop', choices=['desktop', 'mobile'])
ap.add_argument('--out', required=True)
ap.add_argument('--style', default=None, help='JSON with style overrides')
ap.add_argument('--width', type=int, default=1920)
ap.add_argument('--height', type=int, default=1080)
ap.add_argument('--fps', type=int, default=60)
ap.add_argument('--crf', type=int, default=15)
A = ap.parse_args()

WORK = A.work
OW, OH, FPS = A.width, A.height, A.fps
STYLE = {
    'accent': '#ea580c',
    'background': {'from': '#0c162c', 'to': '#1b2e54', 'glowWarm': '#ea580c', 'glowCool': '#508cff', 'grid': True},
    'backgroundImage': None,
    'captionSize': None,       # default 30 desktop / 40 mobile, scaled with output height
    'captionShow': None,       # seconds a caption stays (default 2.8 desktop / 4.0 mobile)
    'cursor': True,
    'ripples': True,
    'window': {'margin': 80, 'top': 45, 'radius': 18},
}
if A.style and os.path.exists(A.style):
    def merge(a, b):
        for k, v in b.items():
            if isinstance(v, dict) and isinstance(a.get(k), dict): merge(a[k], v)
            else: a[k] = v
    merge(STYLE, json.load(open(A.style)))

def hexrgb(s):
    s = s.lstrip('#'); return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))
ACCENT = hexrgb(STYLE['accent'])
SCALE = OH / 1080.0
CAPTION_SIZE = {}

FONT_CANDIDATES = [
    '/usr/share/fonts/opentype/noto/NotoSansCJK-%s.ttc',
    '/usr/share/fonts/noto-cjk/NotoSansCJK-%s.ttc',
    '/usr/share/fonts/truetype/noto/NotoSansCJK-%s.ttc',
    '/System/Library/Fonts/PingFang.ttc',
    'C:/Windows/Fonts/msyh%s.ttc',
]
def font(size, bold=True):
    if STYLE.get('font'):
        return ImageFont.truetype(STYLE['font'], size)
    for pat in FONT_CANDIDATES:
        path = pat % (('Bold' if bold else 'Regular') if '%s' in pat else '')
        if not os.path.exists(path): continue
        for i in range(10):
            try:
                f = ImageFont.truetype(path, size, index=i)
                if path.endswith('.ttc') and 'CJK' in path:
                    if 'SC' in ' '.join(f.getname()): return f
                else: return f
            except OSError: break
        try: return ImageFont.truetype(path, size)
        except OSError: pass
    try:
        out = subprocess.run(['fc-match', '-f', '%{file}', ':lang=zh'], capture_output=True, text=True).stdout.strip()
        if out: return ImageFont.truetype(out, size)
    except Exception: pass
    return ImageFont.load_default()

def ease(t):
    t = min(1.0, max(0.0, t))
    return 4 * t * t * t if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2

def ease_out(t):
    t = min(1.0, max(0.0, t)); return 1 - (1 - t) ** 3

# ---------------------------------------------------------------- background
def background(w, h, scale=1):
    B = STYLE['background']
    if STYLE.get('backgroundImage'):
        im = Image.open(STYLE['backgroundImage']).convert('RGB')
        s = max(w / im.width, h / im.height)
        im = im.resize((int(im.width * s + 1), int(im.height * s + 1)), Image.LANCZOS)
        l, t = (im.width - w) // 2, (im.height - h) // 2
        return np.asarray(im.crop((l, t, l + w, t + h))).copy()
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    u = (x / w * 0.55 + y / h * 0.45)
    c0, c1 = np.array(hexrgb(B['from']), np.float32), np.array(hexrgb(B['to']), np.float32)
    img = c0[None, None] * (1 - u[..., None]) + c1[None, None] * u[..., None]
    for (gx, gy, rad, col, a) in [(0.92, 1.05, 0.55, hexrgb(B['glowWarm']), 0.28), (0.05, -0.1, 0.6, hexrgb(B['glowCool']), 0.16)]:
        d = np.sqrt(((x / w - gx) * w / h) ** 2 + (y / h - gy) ** 2) / rad
        k = np.clip(1 - d, 0, 1) ** 2 * a
        img = img * (1 - k[..., None]) + np.array(col, np.float32)[None, None] * k[..., None]
    if B.get('grid', True):
        step = max(2, int(48 * scale * SCALE))
        grid = ((x.astype(int) % step) < max(1, int(scale))) | ((y.astype(int) % step) < max(1, int(scale)))
        img[grid] = img[grid] * 0.93 + 255 * 0.07 * 0.35
    return np.clip(img, 0, 255).astype(np.uint8)

def rounded_mask(w, h, r, ss=4):
    m = Image.new('L', (w * ss, h * ss), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, w * ss - 1, h * ss - 1], r * ss, fill=255)
    return np.asarray(m.resize((w, h), Image.LANCZOS)).astype(np.float32) / 255.0

def add_shadow(bg, x0, y0, w, h, r, blur, off, alpha):
    sh = Image.new('L', (bg.shape[1], bg.shape[0]), 0)
    ImageDraw.Draw(sh).rounded_rectangle([x0, y0 + off, x0 + w, y0 + h + off], r, fill=int(255 * alpha))
    sh = np.asarray(sh.filter(ImageFilter.GaussianBlur(blur))).astype(np.float32) / 255.0
    return (bg.astype(np.float32) * (1 - sh[..., None])).astype(np.uint8)

# ---------------------------------------------------------------- sprites
def cursor_sprite(h=128):
    s = h / 20.0
    pts = [(0, 0), (0, 16.2), (3.9, 12.6), (6.6, 18.8), (9.3, 17.7), (6.7, 11.6), (12, 11.6)]
    pad = int(3 * s)
    W, H = int(13 * s) + 2 * pad, int(20 * s) + 2 * pad
    img = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    sh = Image.new('L', (W, H), 0)
    ImageDraw.Draw(sh).polygon([(pad + x * s + 0.6 * s, pad + y * s + 1.0 * s) for x, y in pts], fill=110)
    sh = sh.filter(ImageFilter.GaussianBlur(1.2 * s))
    img.paste((0, 0, 0, 255), (0, 0), sh)
    dr = ImageDraw.Draw(img)
    poly = [(pad + x * s, pad + y * s) for x, y in pts]
    dr.polygon(poly, fill=(255, 255, 255, 255))
    cx, cy = pad + 4 * s, pad + 9 * s
    inner = [(cx + (x - cx) * 0.80 + 0.25 * s, cy + (y - cy) * 0.80 + 0.35 * s) for x, y in poly]
    dr.polygon(inner, fill=(17, 17, 20, 255))
    return np.asarray(img).astype(np.float32), (pad, pad)

def blend_rgba(dst, spr, x, y):
    h, w = spr.shape[:2]
    x0, y0, x1, y1 = max(0, x), max(0, y), min(dst.shape[1], x + w), min(dst.shape[0], y + h)
    if x1 <= x0 or y1 <= y0: return
    s = spr[y0 - y:y1 - y, x0 - x:x1 - x]
    a = s[..., 3:4] / 255.0
    d = dst[y0:y1, x0:x1].astype(np.float32)
    dst[y0:y1, x0:x1] = (d * (1 - a) + s[..., :3] * a).astype(np.uint8)

def circle_sprite(r_out, fill_rgba, ring_rgba=None, ring_w=0, ss=3):
    R = int(math.ceil(r_out)) + 3
    img = Image.new('RGBA', (2 * R * ss, 2 * R * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = R * ss
    d.ellipse([c - r_out * ss, c - r_out * ss, c + r_out * ss, c + r_out * ss], fill=fill_rgba,
              outline=ring_rgba, width=int(ring_w * ss) if ring_rgba else 0)
    return np.asarray(img.resize((2 * R, 2 * R), Image.LANCZOS)).astype(np.float32), R

def caption_sprite(text, size=30):
    size = CAPTION_SIZE.get('v', size)
    f = font(size)
    bb = f.getbbox(text)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    px, py = int(size * 0.9), int(size * 0.55)
    W, H = tw + 2 * px, th + 2 * py
    ss = 2
    img = Image.new('RGBA', (W * ss, H * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, W * ss - 1, H * ss - 1], H * ss // 2, fill=(15, 23, 42, 215), outline=(255, 255, 255, 40), width=2)
    img = img.resize((W, H), Image.LANCZOS)
    d = ImageDraw.Draw(img)
    d.text((px - bb[0], py - bb[1]), text, font=f, fill=(255, 255, 255, 255))
    return np.asarray(img).astype(np.float32)

# ---------------------------------------------------------------- timeline from log
class Timeline:
    def __init__(self, log, sync_v):
        self.ev = log['events']
        self.t_sync = [e['t'] for e in self.ev if e['type'] == 'sync'][0]
        self.t_end = [e['t'] for e in self.ev if e['type'] == 'end'][-1]
        self.sync_v = sync_v
        self.moves = [e for e in self.ev if e['type'] in ('move', 'swipe')]
        self.clicks = [e for e in self.ev if e['type'] == 'click']
        self.downs = [(e['t'], e['type']) for e in self.ev if e['type'] in ('down', 'up')]
        self.caps = [e for e in self.ev if e['type'] == 'caption']
        mv = [e for e in self.ev if e['type'] == 'move']
        self.p0 = (mv[0]['x0'], mv[0]['y0']) if mv else tuple(log.get('cursor0', (log['css'][0] * 0.62, log['css'][1] * 0.7)))
    def rel(self, t):
        return (t - self.t_sync) / 1000.0
    def cursor(self, ts):
        pos = self.p0
        for e in self.ev:
            if e['type'] != 'move': continue
            t0 = self.rel(e['t']); dur = e['dur'] / 1000.0
            if ts < t0: break
            k = ease((ts - t0) / dur) if dur > 0 else 1
            x0, y0, cx, cy, x, y = e['x0'], e['y0'], e['cx'], e['cy'], e['x'], e['y']
            pos = ((1 - k) ** 2 * x0 + 2 * (1 - k) * k * cx + k * k * x, (1 - k) ** 2 * y0 + 2 * (1 - k) * k * cy + k * k * y)
        return pos
    def pressed(self, ts):
        p = 0.0
        for e in self.clicks:
            dt = ts - self.rel(e['t'])
            if -0.05 < dt < 0.3: p = max(p, math.sin(min(1, (dt + 0.05) / 0.35) * math.pi))
        held = False
        for t, ty in self.downs:
            if self.rel(t) <= ts: held = ty == 'down'
        return 1.0 if held else p

class Camera:
    def __init__(self, tl, base, to_state, space_w=2560):
        self.base = base
        self.space_w = space_w
        self.segs = []
        for e in tl.ev:
            if e['type'] != 'cam': continue
            t = tl.rel(e['t'])
            frm = self.at(t)
            self.segs.append((t, e.get('dur', 900) / 1000.0, frm, to_state(e)))
    def at(self, t):
        s = self.base
        for (t0, dur, frm, to) in self.segs:
            if t < t0: break
            k = ease((t - t0) / dur)
            lz = math.log(frm[2]) * (1 - k) + math.log(to[2]) * k
            dist = math.hypot(to[0] - frm[0], to[1] - frm[1])
            zmin = min(frm[2], to[2])
            if zmin > 1.05 and dist > 0.55 * self.space_w / zmin:
                target_mid = max(1.0, zmin / (1 + min(0.6, dist / self.space_w)))
                lz -= (math.log(zmin) - math.log(target_mid)) * math.sin(math.pi * k)
            s = (frm[0] + (to[0] - frm[0]) * k, frm[1] + (to[1] - frm[1]) * k, math.exp(lz))
        return s

def target_state(rect, zoom, css2px, SW, SH, xmin=0, ymin=0):
    if rect is None or zoom <= 1.0001: return (SW / 2 + xmin, SH / 2 + ymin, 1.0)
    x, y, w, h = [v * css2px for v in (rect['x'], rect['y'], rect['w'], rect['h'])]
    x += xmin; y += ymin
    z = max(1.0, min(zoom, SW / (w * 1.08), SH / (h * 1.08)))
    cx, cy = x + w / 2, y + h / 2
    hw, hh = SW / (2 * z), SH / (2 * z)
    cx = min(max(cx, xmin + hw), xmin + SW - hw); cy = min(max(cy, ymin + hh), ymin + SH - hh)
    return (cx, cy, z)

# ---------------------------------------------------------------- io
def probe_fps(path):
    s = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=avg_frame_rate', '-of', 'csv=p=0', path], capture_output=True, text=True).stdout.strip()
    try:
        n, d = s.split('/'); return float(n) / float(d)
    except Exception: return 60.0

def reader(path, w, h, ss, crop=None):
    vf = ['crop=%d:%d:0:0' % crop] if crop else []
    args = ['ffmpeg', '-v', 'error', '-ss', '%.4f' % ss, '-i', path] + (['-vf', ','.join(vf)] if vf else []) + ['-f', 'rawvideo', '-pix_fmt', 'rgb24', '-']
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=w * h * 3 * 2)
    n = w * h * 3
    while True:
        b = p.stdout.read(n)
        if len(b) < n: break
        yield np.frombuffer(b, np.uint8).reshape(h, w, 3)

def writer(path):
    return subprocess.Popen(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', '%dx%d' % (OW, OH), '-r', str(FPS), '-i', '-',
                             '-c:v', 'libx264', '-preset', 'medium', '-crf', str(A.crf), '-pix_fmt', 'yuv420p', '-movflags', '+faststart', path], stdin=subprocess.PIPE)

class Captions:
    def __init__(self, tl, show=2.8, fade=0.35):
        self.items = []
        for i, e in enumerate(tl.caps):
            if not e.get('text'): continue
            t0 = tl.rel(e['t'])
            nxt = [tl.rel(c['t']) for c in tl.caps[i + 1:]]
            t1 = min([t0 + show] + nxt)
            self.items.append((t0, t1, caption_sprite(e['text'])))
        self.fade = fade
    def draw(self, img, ts, cx, y):
        for t0, t1, spr in self.items:
            if t0 - 0.01 <= ts <= t1 + self.fade:
                a = min(1, (ts - t0) / self.fade) * min(1, max(0, (t1 + self.fade - ts) / self.fade))
                k = ease_out(min(1, (ts - t0) / 0.45))
                s = spr.copy(); s[..., 3] *= a
                blend_rgba(img, s, int(cx - s.shape[1] / 2), int(y - s.shape[0] / 2 + (1 - k) * 16))

def load_segment():
    raw = os.path.join(WORK, 'raw_%s.mp4' % A.id)
    log = json.load(open(os.path.join(WORK, 'log_%s.json' % A.id)))
    SW, SH = log['px']
    fps_in = probe_fps(raw)
    sync_v = find_sync(raw, SW, SH, fps=fps_in)
    tl = Timeline(log, sync_v)
    # scene markers -> segment time
    sp = os.path.join(WORK, 'scenes_%s.json' % A.id)
    if os.path.exists(sp):
        sc = json.load(open(sp))
        for s in sc: s['time'] = round(tl.rel(s['t']), 3)
        json.dump(sc, open(sp, 'w'), ensure_ascii=False, indent=1)
    return raw, log, tl

# ---------------------------------------------------------------- desktop
def render_desktop():
    raw, log, tl = load_segment()
    SW, SH = log['px']; css2px = SW / log['css'][0]
    cam = Camera(tl, (SW / 2, SH / 2, 1.0), lambda e: target_state(e['rect'], e['zoom'], css2px, SW, SH), SW)
    CAPTION_SIZE['v'] = int((STYLE['captionSize'] or 30) * SCALE)
    caps = Captions(tl, show=STYLE['captionShow'] or 2.8)
    win_cfg = STYLE['window']
    # fit a 16:9 window (same aspect as the capture) with margins like the original (80 px sides, 45 px top)
    mx, mt = win_cfg.get('margin', 80) * SCALE, win_cfg.get('top', 45) * SCALE
    WW = OW - 2 * mx
    WH = WW * SH / SW
    if WH > OH - mt - 45 * SCALE:
        WH = OH - mt - 45 * SCALE; WW = WH * SW / SH
    WW, WH = int(WW) // 2 * 2, int(WH) // 2 * 2
    WX, WY = (OW - WW) // 2, int(mt)
    R = int(win_cfg.get('radius', 18) * SCALE)
    bg = add_shadow(background(OW, OH), WX, WY, WW, WH, R, 28 * SCALE, 18 * SCALE, 0.55)
    mask = rounded_mask(WW, WH, R)
    corner = int(R + 2)
    cur, hot = cursor_sprite(160)
    spr_cache = {}
    dur = tl.rel(tl.t_end)
    n_out = int(dur * FPS)
    w = writer(A.out)
    for i, frame in enumerate(reader(raw, SW, SH, tl.sync_v + 1.0 / FPS)):
        if i >= n_out: break
        ts = (i + 1) / FPS
        cx, cy, z = cam.at(ts)
        cx = min(max(cx, SW / (2 * z)), SW - SW / (2 * z)); cy = min(max(cy, SH / (2 * z)), SH - SH / (2 * z))
        k = WW * z / SW
        x0s, y0s = cx - SW / (2 * z), cy - SH / (2 * z)
        if k < 0.80:
            f0 = WW / SW
            small = cv2.resize(frame, (WW, WH), interpolation=cv2.INTER_AREA)
            kk = k / f0
            M = np.float32([[kk, 0, -x0s * f0 * kk], [0, kk, -y0s * f0 * kk]])
            win = cv2.warpAffine(small, M, (WW, WH), flags=cv2.INTER_LINEAR if kk > 1.001 else cv2.INTER_NEAREST, borderMode=cv2.BORDER_REPLICATE)
        else:
            M = np.float32([[k, 0, -x0s * k], [0, k, -y0s * k]])
            win = cv2.warpAffine(frame, M, (WW, WH), flags=cv2.INTER_CUBIC if k > 1 else cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        win = np.ascontiguousarray(win)
        if STYLE['ripples']:
            for e in tl.clicks:
                dt = ts - tl.rel(e['t'])
                if 0 <= dt < 0.55:
                    p = ease_out(dt / 0.55)
                    rr = (10 + 30 * p) * css2px * k
                    key = ('rip', int(rr * 2), int((1 - p) * 20))
                    if key not in spr_cache:
                        spr_cache[key] = circle_sprite(rr, (255, 255, 255, int(70 * (1 - p))), ACCENT + (int(230 * (1 - p)),), max(1.5, 3 * k))
                    s, Rr = spr_cache[key]
                    px = (e['x'] * css2px - x0s) * k; py = (e['y'] * css2px - y0s) * k
                    blend_rgba(win, s, int(px - Rr), int(py - Rr))
        if STYLE['cursor']:
            mx_, my_ = tl.cursor(ts)
            press = tl.pressed(ts)
            size = int(round(26 * css2px * k * (1 - 0.15 * press)))
            if size not in spr_cache:
                hgt = int(round(cur.shape[0] * size / 160.0)); wdt = int(round(cur.shape[1] * size / 160.0))
                spr_cache[size] = cv2.resize(cur, (max(1, wdt), max(1, hgt)), interpolation=cv2.INTER_AREA)
            cs = spr_cache[size]
            px = (mx_ * css2px - x0s) * k; py = (my_ * css2px - y0s) * k
            hs = size / 160.0
            blend_rgba(win, cs, int(round(px - hot[0] * hs)), int(round(py - hot[1] * hs)))
        out = bg.copy()
        out[WY:WY + WH, WX:WX + WW] = win
        reg = out[WY:WY + WH, WX:WX + WW]
        for (ys, xs) in [(slice(0, corner), slice(0, corner)), (slice(0, corner), slice(WW - corner, WW)), (slice(WH - corner, WH), slice(0, corner)), (slice(WH - corner, WH), slice(WW - corner, WW))]:
            m = mask[ys, xs][..., None]
            reg[ys, xs] = (win[ys, xs] * m + bg[WY:WY + WH, WX:WX + WW][ys, xs] * (1 - m)).astype(np.uint8)
        caps.draw(out, ts, OW / 2, OH - 92 * SCALE)
        w.stdin.write(out.tobytes())
        if i % 600 == 0: print('%s frame %d / %d' % (A.id, i, n_out), flush=True)
    w.stdin.close(); w.wait()
    print('%s done %.2f s' % (A.id, n_out / FPS))

# ---------------------------------------------------------------- mobile
def render_mobile():
    raw, log, tl = load_segment()
    SW, SH = log['px']; css2px = SW / log['css'][0]
    S = 2
    CW, CH = OW * S, OH * S
    bez = int(round(26 * SCALE))
    PW, PH = SW + 2 * bez, SH + 2 * bez
    fit = min(1.0, (CH - 60 * S * SCALE) / PH, (CW * 0.5) / PW)
    if fit < 1.0:  # tall/odd captures: scale the phone down to fit the canvas
        SW2, SH2 = int(SW * fit), int(SH * fit)
    else:
        SW2, SH2 = SW, SH
    PW, PH = SW2 + 2 * bez, SH2 + 2 * bez
    R_out = int(round(118 * SCALE * fit))
    PX, PY = (CW - PW) // 2, (CH - PH) // 2
    SX, SY = PX + bez, PY + bez
    base = background(CW, CH, scale=S)
    base = add_shadow(base, PX, PY, PW, PH, R_out, 50, 30, 0.6)
    ph = Image.fromarray(base)
    d = ImageDraw.Draw(ph)
    d.rounded_rectangle([PX, PY, PX + PW, PY + PH], R_out, fill=(18, 20, 26), outline=(70, 76, 90), width=4)
    base = np.asarray(ph).copy()
    smask = rounded_mask(SW2, SH2, max(4, R_out - bez))[..., None]
    px_scale = SW2 / SW  # screen px -> canvas px
    def mtarget(e):
        if not e['rect'] or e['zoom'] <= 1.0001: return (CW / 2, CH / 2, 1.0)
        r = e['rect']; x, y, w_, h_ = SX + r['x'] * css2px * px_scale, SY + r['y'] * css2px * px_scale, r['w'] * css2px * px_scale, r['h'] * css2px * px_scale
        z = max(1.0, min(e['zoom'], 1.3, CW / (w_ * 1.08), CH / (h_ * 1.08)))
        hw, hh = CW / (2 * z), CH / (2 * z)
        return (min(max(x + w_ / 2, hw), CW - hw), min(max(y + h_ / 2, hh), CH - hh), z)
    cam = Camera(tl, (CW / 2, CH / 2, 1.0), mtarget, CW)
    CAPTION_SIZE['v'] = int((STYLE['captionSize'] or 40) * SCALE)
    caps = Captions(tl, show=STYLE['captionShow'] or 4.0)
    finger = {}
    dur = tl.rel(tl.t_end)
    n_out = int(dur * FPS)
    w = writer(A.out)
    bgpatch = base[SY:SY + SH2, SX:SX + SW2].astype(np.float32)
    for i, frame in enumerate(reader(raw, SW, SH, tl.sync_v + 1.0 / FPS)):
        if i >= n_out: break
        if fit < 1.0: frame = cv2.resize(frame, (SW2, SH2), interpolation=cv2.INTER_AREA)
        ts = (i + 1) / FPS
        canvas = base.copy()
        canvas[SY:SY + SH2, SX:SX + SW2] = (frame * smask + bgpatch * (1 - smask)).astype(np.uint8)
        cx, cy, z = cam.at(ts)
        cx = min(max(cx, CW / (2 * z)), CW - CW / (2 * z)); cy = min(max(cy, CH / (2 * z)), CH - CH / (2 * z))
        k = OW * z / CW
        x0s, y0s = cx - CW / (2 * z), cy - CH / (2 * z)
        M = np.float32([[k, 0, -x0s * k], [0, k, -y0s * k]])
        if k < 0.75:
            f0 = 0.5
            sm = cv2.resize(canvas, (OW, OH), interpolation=cv2.INTER_AREA)
            kk = k / f0
            M = np.float32([[kk, 0, -x0s * f0 * kk], [0, kk, -y0s * f0 * kk]])
            out = cv2.warpAffine(sm, M, (OW, OH), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        else:
            out = cv2.warpAffine(canvas, M, (OW, OH), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        out = np.ascontiguousarray(out)
        def to_out(x, y):
            return ((SX + x * css2px * px_scale - x0s) * k, (SY + y * css2px * px_scale - y0s) * k)
        cs2 = css2px * px_scale
        for e in tl.clicks:
            dt = ts - tl.rel(e['t'])
            if -0.15 < dt < 0.6:
                a = min(1, (dt + 0.15) / 0.15) * min(1, max(0, (0.6 - dt) / 0.2))
                rr = 20 * cs2 * k * (1 - 0.18 * (math.sin(min(1, max(0, dt + 0.05) / 0.3) * math.pi) if dt > -0.05 else 0))
                key = ('f', int(rr * 2), int(a * 20))
                if key not in finger: finger[key] = circle_sprite(rr, (255, 255, 255, int(110 * a)), (30, 30, 40, int(150 * a)), 2)
                s, Rr = finger[key]; px, py = to_out(e['x'], e['y'])
                blend_rgba(out, s, int(px - Rr), int(py - Rr))
                if dt >= 0:
                    p = ease_out(dt / 0.6); r2 = (20 + 34 * p) * cs2 * k
                    key = ('r', int(r2 * 2), int((1 - p) * 20))
                    if key not in finger: finger[key] = circle_sprite(r2, (0, 0, 0, 0), ACCENT + (int(220 * (1 - p)),), 3)
                    s, Rr = finger[key]
                    blend_rgba(out, s, int(px - Rr), int(py - Rr))
        for e in tl.moves:
            if e['type'] != 'swipe': continue
            t0 = tl.rel(e['t']); dd = e['dur'] / 1000.0; dt = ts - t0
            if -0.2 < dt < dd + 0.25:
                a = min(1, (dt + 0.2) / 0.2) * min(1, max(0, (dd + 0.25 - dt) / 0.25))
                p = ease(dt / dd)
                x = e['x0'] + (e['x'] - e['x0']) * p; y = e['y0'] + (e['y'] - e['y0']) * p
                rr = 20 * cs2 * k
                key = ('f', int(rr * 2), int(a * 20))
                if key not in finger: finger[key] = circle_sprite(rr, (255, 255, 255, int(110 * a)), (30, 30, 40, int(150 * a)), 2)
                s, Rr = finger[key]; px, py = to_out(x, y)
                blend_rgba(out, s, int(px - Rr), int(py - Rr))
            caps.draw(out, ts, 330 * SCALE, OH / 2)
        w.stdin.write(out.tobytes())
    w.stdin.close(); w.wait()
    print('%s done %.2f s' % (A.id, n_out / FPS))

if __name__ == '__main__':
    if A.device == 'mobile': render_mobile()
    else: render_desktop()
