#!/usr/bin/env python3
"""demo-video-recorder pipeline driver (called by demo.sh).

  python3 pipeline.py <scenario.json> [--out DIR] [--only record|render|audio] [--no-voice] [--no-music] [--voice] [--music]
"""
import argparse, json, os, shutil, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)

def strip_comments(s):
    out, i, ins = [], 0, False
    while i < len(s):
        c = s[i]; n = s[i + 1] if i + 1 < len(s) else ''
        if ins:
            out.append(c)
            if c == '\\': out.append(n); i += 1
            elif c == '"': ins = False
            i += 1; continue
        if c == '"': ins = True; out.append(c); i += 1; continue
        if c == '/' and n == '/':
            while i < len(s) and s[i] != '\n': i += 1
            continue
        if c == '/' and n == '*':
            i += 2
            while i < len(s) and not (s[i] == '*' and i + 1 < len(s) and s[i + 1] == '/'): i += 1
            i += 2; continue
        out.append(c); i += 1
    return ''.join(out)

def load_scenario(p):
    return json.loads(strip_comments(open(p, encoding='utf-8').read()))

def sh(args, **kw):
    print('+', ' '.join(str(a) for a in args), flush=True)
    subprocess.run(args, check=True, **kw)

def probe(path, entries='format=duration'):
    return subprocess.run(['ffprobe', '-v', 'error', '-show_entries', entries, '-of', 'csv=p=0', path], capture_output=True, text=True).stdout.strip()

def flag(v, default=False):
    if v is None: return default
    if isinstance(v, bool): return v
    if isinstance(v, dict): return bool(v.get('enabled', default))
    return bool(v)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('scenario')
    ap.add_argument('--out', default=None)
    ap.add_argument('--work', default=None)
    ap.add_argument('--only', choices=['record', 'render', 'audio'], default=None, help='record: only record; render: re-render from existing raw recordings; audio: only redo audio')
    ap.add_argument('--voice', dest='voice', action='store_true', default=None)
    ap.add_argument('--no-voice', dest='voice', action='store_false')
    ap.add_argument('--music', dest='music', action='store_true', default=None)
    ap.add_argument('--no-music', dest='music', action='store_false')
    A = ap.parse_args()

    spath = os.path.abspath(A.scenario)
    sdir = os.path.dirname(spath)
    S = load_scenario(spath)
    name = S.get('name') or os.path.splitext(os.path.basename(spath))[0]
    out_dir = os.path.abspath(A.out or os.path.join(sdir, S.get('outputDir', 'demo-out')))
    work = os.path.abspath(A.work or os.path.join(out_dir, 'work'))
    os.makedirs(work, exist_ok=True)
    segs = S.get('segments') or []
    if not segs: sys.exit('scenario has no "segments"')
    for i, s in enumerate(segs):
        s.setdefault('id', 'desktop' if i == 0 and (s.get('device', 'desktop') == 'desktop') else ('mobile' if s.get('device') == 'mobile' else 'seg%d' % i))
    ids = [s['id'] for s in segs]
    if len(set(ids)) != len(ids): sys.exit('segment ids must be unique: %s' % ids)
    outcfg = S.get('output', {}) if isinstance(S.get('output'), dict) else {}
    OW, OH, FPS = outcfg.get('width', 1920), outcfg.get('height', 1080), outcfg.get('fps', 60)
    style_path = os.path.join(work, 'style.json')
    json.dump(S.get('style', {}), open(style_path, 'w'), ensure_ascii=False)

    # resolved copy so record.mjs sees the same segment ids
    resolved = os.path.join(work, 'scenario.resolved.json')
    json.dump(S, open(resolved, 'w'), ensure_ascii=False, indent=1)

    if S.get('setup'):
        sh(S['setup'], shell=True, cwd=sdir)

    # ---- record
    if A.only in (None, 'record'):
        for i, s in enumerate(segs):
            sh(['node', os.path.join(HERE, 'record.mjs'), resolved, str(i), work], cwd=HERE, env=dict(os.environ, DVR_SCENARIO_DIR=sdir))
    if A.only == 'record': return

    # ---- render
    if A.only in (None, 'render'):
        for s in segs:
            sh([sys.executable, os.path.join(HERE, 'render.py'), '--work', work, '--id', s['id'], '--device', s.get('device', 'desktop'),
                '--out', os.path.join(work, 'seg_%s.mp4' % s['id']), '--style', style_path, '--width', str(OW), '--height', str(OH),
                '--fps', str(FPS), '--crf', str(outcfg.get('crf', 15))])

    # ---- join + timeline of segments in the final video
    xf = float(S.get('transition', {}).get('duration', 0.7)) if isinstance(S.get('transition'), dict) else float(S.get('transition', 0.7))
    durs = [float(probe(os.path.join(work, 'seg_%s.mp4' % i))) for i in ids]
    offsets, t = {}, 0.0
    for k, i in enumerate(ids):
        offsets[i] = t
        t += durs[k] - (xf if k < len(ids) - 1 else 0)
    silent = os.path.join(out_dir, name + '.mp4')
    if A.only != 'audio':
        if len(ids) == 1:
            shutil.copyfile(os.path.join(work, 'seg_%s.mp4' % ids[0]), silent)
        else:
            args = ['ffmpeg', '-v', 'error', '-y']
            for i in ids: args += ['-i', os.path.join(work, 'seg_%s.mp4' % i)]
            fc, prev = [], '[0:v]'
            for k in range(1, len(ids)):
                lbl = '[v%d]' % k
                fc.append('%s[%d:v]xfade=transition=%s:duration=%.3f:offset=%.3f%s' % (prev, k, S.get('transition', {}).get('type', 'fade') if isinstance(S.get('transition'), dict) else 'fade', xf, offsets[ids[k]], lbl))
                prev = lbl
            fc.append('%sformat=yuv420p[v]' % prev)
            args += ['-filter_complex', ';'.join(fc), '-map', '[v]', '-r', str(FPS), '-c:v', 'libx264', '-preset', 'slow', '-crf', str(outcfg.get('crf', 18)),
                     '-profile:v', 'high', '-movflags', '+faststart', silent]
            sh(args)

    # ---- scenes (segment time -> final video time)
    scenes = {}
    for i in ids:
        p = os.path.join(work, 'scenes_%s.json' % i)
        if os.path.exists(p):
            for sc in json.load(open(p)):
                if 'time' in sc: scenes[sc['id']] = round(offsets[i] + sc['time'], 3)

    # ---- audio (optional)
    vo = S.get('voiceover', S.get('narration'))
    mu = S.get('music')
    use_voice = A.voice if A.voice is not None else flag(vo, False)
    use_music = A.music if A.music is not None else flag(mu, False)
    final = silent
    if use_voice or use_music:
        lines = []
        if use_voice:
            src = vo.get('lines', []) if isinstance(vo, dict) else []
            for n, l in enumerate(src):
                if isinstance(l, str): l = {'text': l}
                l = dict(l); l.setdefault('id', 'l%02d' % (n + 1))
                lines.append(l)
            if not lines: print('warning: voiceover enabled but no lines given')
        tl = {'lines': lines, 'scenes': scenes}
        tlp = os.path.join(work, 'timeline.json')
        json.dump(tl, open(tlp, 'w'), ensure_ascii=False, indent=1)
        music = None
        if use_music:
            mf = mu.get('file') if isinstance(mu, dict) else (mu if isinstance(mu, str) else None)
            if mf:
                music = mf if os.path.isabs(mf) else os.path.join(sdir, mf)
                if not os.path.exists(music): sys.exit('music file not found: ' + music)
            else:
                music = os.path.join(SKILL, 'assets', 'music_advertime_cc0.mp3')
                if not os.path.exists(music): sys.exit('no music file: set music.file in the scenario')
        final = os.path.join(out_dir, name + ('_voiceover' if use_voice else '_music') + '.mp4')
        args = [sys.executable, os.path.join(HERE, 'audio.py'), '--video', silent, '--timeline', tlp, '--out', final, '--workdir', os.path.join(work, 'audio')]
        if isinstance(vo, dict):
            if vo.get('voice'): args += ['--voice', vo['voice']]
            if vo.get('rate'): args += ['--rate', vo['rate']]
        if music: args += ['--music', music]
        if isinstance(mu, dict) and mu.get('db') is not None: args += ['--music-db', str(mu['db'])]
        sh(args)

    # ---- gif preview (optional)
    gif = S.get('gif')
    if flag(gif, False) and A.only != 'audio':
        g = gif if isinstance(gif, dict) else {}
        gp = os.path.join(out_dir, name + '.gif')
        sh(['ffmpeg', '-v', 'error', '-y', '-ss', str(g.get('start', 0)), '-t', str(g.get('duration', 8)), '-i', final,
            '-vf', 'fps=%d,scale=%d:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=160[p];[b][p]paletteuse=dither=bayer:bayer_scale=4' % (g.get('fps', 12), g.get('width', 800)), gp])

    # ---- summary
    json.dump({'segments': {i: {'offset': offsets[i], 'duration': d} for i, d in zip(ids, durs)}, 'scenes': scenes}, open(os.path.join(out_dir, name + '.timeline.json'), 'w'), ensure_ascii=False, indent=1)
    print('\n=== outputs ===')
    for p in sorted(os.listdir(out_dir)):
        fp = os.path.join(out_dir, p)
        if os.path.isfile(fp) and p.startswith(name):
            info = ''
            if p.endswith('.mp4'):
                info = probe(fp, 'stream=codec_type,width,height,r_frame_rate') .replace('\n', ' ') + '  duration=' + probe(fp) + 's'
            print(' ', fp, info)
    if scenes: print('scene markers (final video time):', json.dumps(scenes, ensure_ascii=False))

if __name__ == '__main__':
    main()
