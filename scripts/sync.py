import subprocess, numpy as np, sys

def find_sync(path, w=0, h=0, maxsec=6, fps=60.0):
    """Return video time (s) of the first non-magenta frame after the magenta sync flash."""
    sw, sh = 64, 36
    p = subprocess.Popen(['ffmpeg', '-v', 'error', '-t', str(maxsec), '-i', path, '-vf', 'scale=%d:%d' % (sw, sh), '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    seen = False; i = 0
    while True:
        b = p.stdout.read(sw * sh * 3)
        if len(b) < sw * sh * 3: break
        f = np.frombuffer(b, np.uint8).reshape(sh, sw, 3).astype(int)
        mag = np.mean((f[..., 0] > 200) & (f[..., 1] < 60) & (f[..., 2] > 200)) > 0.9
        if mag: seen = True
        elif seen:
            p.kill(); return i / fps
        i += 1
    p.kill(); raise RuntimeError('sync flash not found in ' + path)

if __name__ == '__main__':
    print(find_sync(sys.argv[1]))
