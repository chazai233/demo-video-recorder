#!/usr/bin/env python3
"""demo-video-recorder: optional narration (edge-tts) + background music for the finished video.

  python3 audio.py --video demo.mp4 --timeline timeline.json --out demo_audio.mp4 [--voice zh-CN-YunxiNeural --rate +3%]
                   [--music music.mp3] [--music-db -20]

timeline.json: {"lines": [{"id": "s01", "text": "...", "time": 0.8 | null, "scene": "...", "voice": optional}], "scenes": {"s01": 0.0, ...}}
A line with "time" is placed at that second of the final video; otherwise it starts 0.4 s after its scene marker.
Lines are pushed later automatically if they would overlap the previous line, and sped up slightly if they would run past the video end.
Writes narration.srt / narration.txt next to the output. Needs numpy + ffmpeg; edge-tts only when narration is used."""
import argparse, json, os, re, shutil, subprocess, sys
import numpy as np

SR = 44100
ap = argparse.ArgumentParser()
ap.add_argument('--video', required=True)
ap.add_argument('--timeline', required=True)
ap.add_argument('--out', required=True)
ap.add_argument('--voice', default='zh-CN-YunxiNeural')
ap.add_argument('--rate', default='+3%')
ap.add_argument('--music', default=None)
ap.add_argument('--music-db', type=float, default=None, help='music level; default -19 dB relative to voice, or -20 dB absolute without voice')
ap.add_argument('--workdir', default=None)
A = ap.parse_args()
WD = A.workdir or os.path.join(os.path.dirname(os.path.abspath(A.out)), 'voiceover')
os.makedirs(WD, exist_ok=True)

def run(args):
    return subprocess.run(args, capture_output=True)

def probe(path):
    return float(run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', path]).stdout)

def load(path, af=None):
    args = ['ffmpeg', '-v', 'error', '-i', path] + (['-af', af] if af else []) + ['-f', 'f32le', '-ac', '2', '-ar', str(SR), '-']
    return np.frombuffer(run(args).stdout, np.float32).reshape(-1, 2).copy()

def save(path, x):
    p = subprocess.Popen(['ffmpeg', '-v', 'error', '-y', '-f', 'f32le', '-ac', '2', '-ar', str(SR), '-i', '-', '-c:a', 'pcm_f32le', path], stdin=subprocess.PIPE)
    p.communicate(x.astype(np.float32).tobytes())

def trim(src):
    return load(src, 'silenceremove=start_periods=1:start_threshold=-50dB,areverse,silenceremove=start_periods=1:start_threshold=-50dB,areverse')

def rms_db(x):
    return 20 * np.log10(np.sqrt(np.mean(x ** 2)) + 1e-12)

def speech_mask(voice):
    mono = voice.mean(axis=1)
    hop = int(0.01 * SR)
    n = max(1, len(mono) // hop)
    env = np.array([np.sqrt(np.mean(mono[i * hop:(i + 1) * hop] ** 2)) for i in range(n)])
    thr = env.max() * 10 ** (-32 / 20)
    m = (env > thr).astype(float)
    idx = np.where(m > 0)[0]
    for a, b in zip(idx[:-1], idx[1:]):
        if 1 < b - a <= 25: m[a:b] = 1
    out = np.zeros_like(m); g = 0.0
    a_att = np.exp(-10 / 25.0); a_rel = np.exp(-10 / 450.0)
    for i, v in enumerate(m):
        g = (a_att * g + (1 - a_att) * v) if v > g else (a_rel * g + (1 - a_rel) * v)
        out[i] = g
    return np.interp(np.arange(len(mono)), np.arange(n) * hop + hop / 2, out)

def find_edge_tts():
    if os.environ.get('EDGE_TTS'): return [os.environ['EDGE_TTS']]
    if shutil.which('edge-tts'): return ['edge-tts']
    r = run([sys.executable, '-c', 'import edge_tts'])
    if r.returncode == 0: return [sys.executable, '-m', 'edge_tts']
    sys.exit('edge-tts not found: pip install edge-tts (or set EDGE_TTS=/path/to/edge-tts)')

T = json.load(open(A.timeline))
vdur = probe(A.video)
N = int(round(vdur * SR))
lines = T.get('lines', [])
scenes = T.get('scenes', {})

# ---------------------------------------------------------------- narration
voice = np.zeros((N, 2), np.float32)
placed = []
if lines:
    EDGE = find_edge_tts()
    prev_end = 0.0
    for i, s in enumerate(lines):
        lid = s.get('id') or 'l%02d' % (i + 1)
        text = s['text']
        start = s.get('time')
        if start is None:
            sc = s.get('scene', lid)
            if sc not in scenes: sys.exit('narration line %s: no "time" and scene "%s" not found (known scenes: %s)' % (lid, sc, ', '.join(scenes)))
            start = scenes[sc] + s.get('offset', 0.4)
        start = max(float(start), prev_end + 0.25 if placed else 0.0)
        v, r = s.get('voice', A.voice), s.get('rate', A.rate)
        mp3 = os.path.join(WD, '%s.mp3' % lid)
        meta = mp3 + '.txt'
        key = '%s|%s|%s' % (v, r, text)
        if not (os.path.exists(mp3) and os.path.exists(meta) and open(meta).read() == key):
            subprocess.run(EDGE + ['--voice', v, '--rate=%s' % r, '--text', text, '--write-media', mp3], check=True)
            open(meta, 'w').write(key)
        x = trim(mp3)
        avail = vdur - 0.2 - start
        if len(x) / SR > avail > 0.5:  # speed up a little rather than cut the last words
            tempo = min(1.35, (len(x) / SR) / avail)
            tmp = os.path.join(WD, '%s_fast.wav' % lid)
            save(tmp, x)
            run(['ffmpeg', '-v', 'error', '-y', '-i', tmp, '-af', 'atempo=%.4f' % tempo, '-c:a', 'pcm_f32le', tmp + '.o.wav'])
            x = load(tmp + '.o.wav')
            print('note: line %s sped up x%.2f to fit the video' % (lid, tempo))
        a = int(round(start * SR)); b = min(N, a + len(x))
        voice[a:b] += x[:b - a]
        placed.append(dict(s, id=lid, start=start, end=b / SR))
        prev_end = b / SR
    save(os.path.join(WD, 'voice_track.wav'), voice)

# ---------------------------------------------------------------- music
mix = voice.copy()
if A.music:
    bed = load(A.music)
    if len(bed) < N:  # loop with a short crossfade
        reps = int(np.ceil(N / len(bed)))
        bed = np.concatenate([bed] * reps)
    bed = bed[:N]
    t = np.arange(N) / SR
    bed = bed * (np.clip(t / 1.5, 0, 1) * np.clip((vdur - t) / 2.5, 0, 1))[:, None]
    if lines:
        DUCK_DB = -19.0
        mask = speech_mask(voice)
        sp = mask > 0.5
        v_db = rms_db(voice[sp]); m_db = rms_db(bed[sp])
        base = 10 ** ((v_db + DUCK_DB - m_db) / 20)
        first, last = placed[0]['start'], placed[-1]['end']
        lift_db = np.where((t < first) | (t > last), 14.0, 9.0)
        k = int(0.4 * SR); lift_db = np.convolve(lift_db, np.ones(k) / k, mode='same')
        gain = base * 10 ** (lift_db * (1 - mask) / 20)
        music = bed * gain[:, None]
        if A.music_db is not None:  # extra trim relative to the default
            music *= 10 ** ((A.music_db + 19.0) / 20)
    else:
        target = A.music_db if A.music_db is not None else -20.0
        music = bed * 10 ** ((target - rms_db(bed)) / 20)
    mix = mix + music

save(os.path.join(WD, 'mix_raw.wav'), mix)
p = run(['ffmpeg', '-hide_banner', '-i', os.path.join(WD, 'mix_raw.wav'), '-af', 'loudnorm=I=-16:TP=-2.0:LRA=11:print_format=json', '-f', 'null', '-'])
m = json.loads(re.search(r'\{[^{}]*"input_i"[^{}]*\}', p.stderr.decode()).group(0))
af = ('loudnorm=I=-16:TP=-2.0:LRA=11:linear=true:measured_I=%s:measured_TP=%s:measured_LRA=%s:measured_thresh=%s:offset=%s,aresample=%d,apad,atrim=0:%.4f'
      % (m['input_i'], m['input_tp'], m['input_lra'], m['input_thresh'], m['target_offset'], SR, vdur))
run(['ffmpeg', '-v', 'error', '-y', '-i', os.path.join(WD, 'mix_raw.wav'), '-af', af, '-c:a', 'pcm_s16le', os.path.join(WD, 'mix_final.wav')])
subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', A.video, '-i', os.path.join(WD, 'mix_final.wav'), '-map', '0:v:0', '-map', '1:a:0',
                '-c:v', 'copy', '-t', '%.4f' % vdur, '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-movflags', '+faststart', A.out], check=True)

def ts(x, srt=False):
    h, r = divmod(x, 3600); mi, r = divmod(r, 60)
    return ('%02d:%02d:%06.3f' % (h, mi, r)).replace('.', ',' if srt else '.')
if placed:
    base = os.path.splitext(A.out)[0]
    with open(base + '.narration.srt', 'w') as f:
        for i, s in enumerate(placed, 1):
            f.write('%d\n%s --> %s\n%s\n\n' % (i, ts(s['start'], True), ts(s['end'], True), s['text']))
    with open(base + '.narration.txt', 'w') as f:
        for s in placed:
            f.write('[%s -> %s]  %s  %s\n' % (ts(s['start']), ts(s['end']), s['id'], s['text']))
    print('narration timing:')
    for s in placed: print('  %s  %6.2f - %6.2f  %s' % (s['id'], s['start'], s['end'], s['text']))
print('wrote', A.out)
