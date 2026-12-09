"""Cut one continuous VIDEO take into short vertical clips, driven by the same alignment the radioplay uses.

The script's dialogue lines are located in the take (rp.align), each line is trimmed to its speech, the gaps
are tightened, and the kept lines are joined in script order. [VARIANT]/[BODY] produce several files from one
take. Captions and [STAMP] text are burned in with libass. Nothing here knows about any particular show."""
import difflib, hashlib, json, math, os, subprocess
import numpy as np
from .mix import ffmpeg, find_asset, load_mono

FPS = 30
SHAPES = {'9:16': (1080, 1920), '1:1': (1080, 1080), '4:5': (1080, 1350), '16:9': (1920, 1080)}
IMG_EXT = ['.png', '.jpg', '.jpeg']
VID_EXT = ['.mp4', '.mov', '.mkv', '.webm']


# ----------------------------------------------------------------------------- script structure

def parse_format(lines):
    """[FORMAT 9:16 captions=on tighten=0.15] -> dict. Defaults suit a vertical short."""
    fmt = {'shape': '9:16', 'captions': True, 'tighten': 0.15}
    for l in lines:
        if l.kind != 'format':
            continue
        for tok in l.arg.split():
            if '=' in tok:
                k, v = tok.split('=', 1)
                k = k.lower()
                if k == 'captions':
                    fmt['captions'] = v.lower() in ('on', 'yes', 'true', '1')
                elif k == 'tighten':
                    fmt['tighten'] = float(v)
            elif tok in SHAPES:
                fmt['shape'] = tok
    return fmt


def sections(lines):
    """Split the script into head (before any [VARIANT]/[BODY]), variants {name: [lines]}, and body."""
    head, body, variants, order = [], [], {}, []
    cur = head
    for l in lines:
        if l.kind == 'format':
            continue
        if l.kind == 'variant':
            name = l.arg.strip() or f'V{len(order) + 1}'
            variants[name] = []
            order.append(name)
            cur = variants[name]
        elif l.kind == 'body':
            cur = body
        else:
            cur.append(l)
    return head, [(n, variants[n]) for n in order], body


# ----------------------------------------------------------------------------- where each line really is

def word_extents(dlg, asr_words, min_ratio=0.7):
    """For each dialogue line, the (start, end) of its LAST good reading in the transcript, or nothing if no
    stretch of the transcript matches it well. Search between the neighbouring lines; take the best-matching
    window, then move to a later one only if it does not overlap and matches about as well (a clean re-read
    after a flub). Never widen a window just because a wider one scores nearly the same."""
    out = {}
    for i, l in enumerate(dlg):
        n = len(l.words)
        if n == 0:
            continue
        lo = dlg[i - 1].start if i and dlg[i - 1].start is not None else 0.0
        hi = dlg[i + 1].end if i + 1 < len(dlg) and dlg[i + 1].end is not None else 1e9
        region = [k for k, (_, s, e) in enumerate(asr_words) if s >= lo - 0.2 and e <= hi + 0.2]
        cands = []
        for w in range(max(1, n - 2), n + 3):
            for a0 in range(0, max(1, len(region) - w + 1)):
                ks = region[a0:a0 + w]
                if not ks:
                    continue
                r = difflib.SequenceMatcher(a=l.words, b=[asr_words[k][0] for k in ks], autojunk=False).ratio()
                if r >= min_ratio:
                    cands.append((r, ks[0], ks[-1]))
        if not cands:
            continue
        top = max(c[0] for c in cands)
        cur = max((c for c in cands if c[0] == top), key=lambda c: c[1])
        while True:
            later = [c for c in cands if c[1] > cur[2] and c[0] >= top - 0.1]
            if not later:
                break
            best = max(c[0] for c in later)
            cur = max((c for c in later if c[0] == best), key=lambda c: c[1])
        out[l.idx] = (asr_words[cur[1]][1], asr_words[cur[2]][2])
    return out


def speech_extents(lines, segs, fine_chunks, word_ext, pad):
    """For each dialogue line: the stretch of the take to keep. Start from the line's segment (boundaries in
    the middle of real pauses), keep only the speech inside it, and when the line was read more than once keep
    from the reading the word aligner chose (its LAST good one) onward, so the flub is dropped."""
    out = {}
    for l, s, e in segs:
        inside = [(max(s, a), min(e, b)) for a, b in fine_chunks if b > s + 0.02 and a < e - 0.02]
        if not inside:
            out[l.idx] = (s, e)
            continue
        w = word_ext.get(l.idx)
        if w:
            keep = [c for c in inside if c[1] > w[0] - 0.05 and c[0] < w[1] + 0.05]
            if keep:
                inside = keep
        a, b = inside[0][0], inside[-1][1]
        out[l.idx] = (max(s, a - pad), min(e, b + pad))
    return out


# ----------------------------------------------------------------------------- plan one output file

def plan(items, extents):
    """Walk the items of one output in order -> (segments, stamps). A segment is one dialogue line with the
    picture state in force when it starts; stamps are (t, text|None) changes in OUTPUT time."""
    segs, stamps, warnings = [], [], []
    pic, zoom, stamp_pending, t = ('cam', None), 1.0, [], 0.0
    for l in items:
        if l.kind == 'cam':
            pic, zoom = ('cam', None), 1.0
            for tok in l.arg.split():
                if tok.lower().startswith('zoom='):
                    zoom = max(1.0, float(tok.split('=', 1)[1]))
        elif l.kind == 'cut':
            pic, zoom = ('cut', l.arg.strip()), 1.0
        elif l.kind == 'stamp':
            stamps.append((t, None if l.arg.strip().lower() == 'off' else l.arg))
        elif l.kind == 'pause':
            try:
                secs = float(l.arg)
            except ValueError:
                warnings.append(f'bad [PAUSE {l.arg}] (src line {l.src_line}); ignored'); continue
            if segs:
                segs[-1]['pause'] += secs
                t += secs
        elif l.kind == 'dialogue':
            s, e = extents[l.idx]
            segs.append({'line': l, 'src': (s, e), 'dur': e - s, 'pic': pic, 'zoom': zoom, 'pause': 0.0, 't': t})
            t += e - s
        elif l.kind in ('card', 'overlay', 'sfx', 'music'):
            warnings.append(f'[{l.kind.upper()}] is not supported in clips yet (src line {l.src_line}); ignored')
    return segs, stamps, t, warnings


# ----------------------------------------------------------------------------- text: captions and stamps

def _ass_time(t):
    t = max(0.0, t)
    h, r = divmod(t, 3600); m, s = divmod(r, 60)
    return f'{int(h)}:{int(m):02}:{s:05.2f}'


def _ass_text(s):
    return s.replace('\\', '/').replace('{', '(').replace('}', ')').replace('\n', '\\N')


def caption_chunks(segs, max_words=3, max_chars=18):
    """Short caption groups timed inside each line by word length (the line's own in/out are exact; the split
    inside the line is proportional, which is close enough at two or three words a group)."""
    out = []
    for sg in segs:
        words = sg['line'].text.split()
        if not words:
            continue
        groups, cur = [], []
        for w in words:
            if cur and (len(cur) >= max_words or len(' '.join(cur + [w])) > max_chars):
                groups.append(cur); cur = []
            cur.append(w)
        if cur:
            groups.append(cur)
        weights = [sum(len(w) + 1 for w in g) for g in groups]
        tot = float(sum(weights))
        t = sg['t']
        for g, wgt in zip(groups, weights):
            d = sg['dur'] * wgt / tot
            out.append((t, t + d, ' '.join(g)))
            t += d
    return out


def write_ass(path, W, H, captions, stamps, total, font='Arial'):
    cap_size, stamp_size = int(H * 0.044), int(H * 0.028)
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{font},{cap_size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,6,2,2,80,80,{int(H * 0.23)},1
Style: Stamp,{font},{stamp_size},&H00D6E2E7,&H00D6E2E7,&H001A120E,&H001A120E,-1,0,0,0,100,100,0,0,3,14,0,8,80,80,{int(H * 0.12)},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    for i, (t, text) in enumerate(stamps):
        if text is None:
            continue
        end = stamps[i + 1][0] if i + 1 < len(stamps) else total
        if end - t > 0.05:
            ev.append(f'Dialogue: 1,{_ass_time(t)},{_ass_time(end)},Stamp,,0,0,0,,{_ass_text(text)}')
    for a, b, text in captions:
        ev.append(f'Dialogue: 0,{_ass_time(a)},{_ass_time(b)},Cap,,0,0,0,,{_ass_text(text)}')
    with open(path, 'w', encoding='utf-8') as f:
        f.write(head + '\n'.join(ev) + '\n')


def write_srt(path, segs):
    def ts(t):
        h, r = divmod(t, 3600); m, s = divmod(r, 60)
        return f'{int(h):02}:{int(m):02}:{int(s):02},{int((s % 1) * 1000):03}'
    with open(path, 'w', encoding='utf-8') as f:
        for n, sg in enumerate(segs, 1):
            f.write(f"{n}\n{ts(sg['t'])} --> {ts(sg['t'] + sg['dur'])}\n{sg['line'].text}\n\n")


# ----------------------------------------------------------------------------- two-device sound

def sync_offset(cam_wav, ext_wav, sr=4000, window=240):
    """Seconds to add to a camera time to get the matching time in the external recording, by cross-correlating
    the first few minutes of both. A clap at the start makes this unambiguous; speech alone usually suffices."""
    a = load_mono(cam_wav, sr)[:sr * window]
    b = load_mono(ext_wav, sr)[:sr * window]
    a = a - a.mean(); b = b - b.mean()
    n = 1 << int(math.ceil(math.log2(len(a) + len(b))))
    corr = np.fft.irfft(np.fft.rfft(b, n) * np.conj(np.fft.rfft(a, n)), n)
    k = int(np.argmax(corr))
    if k > n // 2:
        k -= n
    peak = float(corr[k]) / (float(np.linalg.norm(a) * np.linalg.norm(b)) or 1.0)
    return k / sr, peak


def conform_external(ext_wav, offset, out_wav, sr=48000):
    """Write the external recording on the camera's timeline (trim its head, or pad it with silence)."""
    if offset >= 0:
        ffmpeg(['-ss', f'{offset:.4f}', '-i', ext_wav, '-ac', '1', '-ar', str(sr), '-c:a', 'pcm_s16le', out_wav])
    else:
        ms = int(round(-offset * 1000))
        ffmpeg(['-i', ext_wav, '-af', f'adelay={ms}:all=1', '-ac', '1', '-ar', str(sr), '-c:a', 'pcm_s16le', out_wav])


# ----------------------------------------------------------------------------- render

def _even(x):
    x = int(round(x))
    return x + (x % 2)


def _cover(W, H, zoom=1.0):
    zw, zh = _even(W * zoom), _even(H * zoom)
    return f'fps={FPS},scale={zw}:{zh}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1'


def render_segment(sg, video, audio, project, work, W, H, shot_pos, warnings):
    """One line -> one mezzanine file (cached on everything that affects it)."""
    s, e = sg['src']
    dur, pause = e - s, sg['pause']
    kind, name = sg['pic']
    key = hashlib.md5(json.dumps([os.path.abspath(video), os.path.getmtime(video), os.path.getmtime(audio),
                                  round(s, 3), round(e, 3), kind, name, sg['zoom'], pause, W, H,
                                  shot_pos.get(name, 0.0)]).encode()).hexdigest()[:12]
    out = os.path.join(work, f'seg-{key}.mkv')
    vf = _cover(W, H, sg['zoom'])
    af = f'afade=t=in:d=0.012,afade=t=out:st={max(0.0, dur - 0.012):.3f}:d=0.012'
    if pause:
        vf += f',tpad=stop_mode=clone:stop_duration={pause:.3f}'
        af += f',apad=pad_dur={pause:.3f}'
    src = None
    if kind == 'cut':
        shots = os.path.join(project, 'shots')
        img, vid = find_asset(shots, name, IMG_EXT), find_asset(shots, name, VID_EXT)
        if vid:
            pos = shot_pos.get(name, 0.0)
            src = ['-ss', f'{pos:.3f}', '-t', f'{dur:.3f}', '-i', vid]
            shot_pos[name] = pos + dur
        elif img:
            src = ['-loop', '1', '-framerate', str(FPS), '-t', f'{dur:.3f}', '-i', img]
        else:
            w = f'shot {name!r} not found in shots/; stayed on camera'
            if w not in warnings:
                warnings.append(w)
    if src is None:
        src = ['-ss', f'{s:.3f}', '-t', f'{dur:.3f}', '-i', video]
    if not os.path.exists(out):
        ffmpeg([*src, '-ss', f'{s:.3f}', '-t', f'{dur:.3f}', '-i', audio,
                '-map', '0:v:0', '-map', '1:a:0', '-vf', vf, '-af', af, '-t', f'{dur + pause:.3f}',
                '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '16', '-pix_fmt', 'yuv420p',
                '-c:a', 'pcm_s16le', '-ar', '48000', '-ac', '1', out])
    return out


def render_clip(name, segs, stamps, total, video, audio, project, out_dir, fmt, warnings, font='Arial'):
    W, H = SHAPES[fmt['shape']]
    work = os.path.join(out_dir, 'segments')
    os.makedirs(work, exist_ok=True)
    shot_pos = {}
    files = [render_segment(sg, video, audio, project, work, W, H, shot_pos, warnings) for sg in segs]
    lst = os.path.join(out_dir, f'{name}.concat.txt')
    with open(lst, 'w', encoding='utf-8') as f:
        for p in files:
            f.write("file 'segments/" + os.path.basename(p) + "'\n")
    shown = int(round(total))
    stamps = [(t, None if x is None else x.replace('{runtime}', str(shown))) for t, x in stamps]
    ass = f'{name}.ass'
    write_ass(os.path.join(out_dir, ass), W, H, caption_chunks(segs) if fmt['captions'] else [], stamps, total, font)
    write_srt(os.path.join(out_dir, f'{name}.srt'), segs)
    mp4 = os.path.join(out_dir, f'{name}.mp4')
    # run inside out_dir with relative names: the ass filter's path escaping on Windows drive letters is a trap
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'concat', '-safe', '0',
                    '-i', os.path.basename(lst), '-vf', f'ass={ass}', '-af', 'loudnorm=I=-14:TP=-1.5:LRA=11',
                    '-c:v', 'libx264', '-preset', 'medium', '-crf', '18', '-pix_fmt', 'yuv420p',
                    '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-movflags', '+faststart',
                    os.path.basename(mp4)], check=True, cwd=out_dir)
    return mp4
