"""Slice the single take at line boundaries, run each slice through its speaker's
filter chain, crossfade the joins, drop in SFX, and write the mixed track plus a
cue sheet (in OUTPUT time, so retakes of different length don't break cuts)."""
import os, subprocess, tempfile, json
import numpy as np
import soundfile as sf


def ffmpeg(args):
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', *args], check=True)


def load_mono(path, sr):
    """Any audio file -> float32 mono numpy at sr (via ffmpeg)."""
    with tempfile.NamedTemporaryFile(suffix='.wav', delete=False) as t:
        tmp = t.name
    ffmpeg(['-i', path, '-ac', '1', '-ar', str(sr), '-c:a', 'pcm_f32le', tmp])
    data, _ = sf.read(tmp, dtype='float32')
    os.unlink(tmp)
    return data


def apply_fx(chunk, sr, fx, gain_db=0.0):
    if not fx and not gain_db:
        return chunk
    chain = fx or 'anull'
    if gain_db:
        chain += f',volume={gain_db}dB'
    with tempfile.TemporaryDirectory() as d:
        src, dst = os.path.join(d, 'in.wav'), os.path.join(d, 'out.wav')
        sf.write(src, chunk, sr, subtype='FLOAT')
        ffmpeg(['-i', src, '-af', chain, '-ac', '1', '-ar', str(sr), '-c:a', 'pcm_f32le', dst])
        out, _ = sf.read(dst, dtype='float32')
    return out


def crossfade_concat(chunks, sr, ms):
    n = int(sr * ms / 1000)
    out = chunks[0].copy()
    starts = [0]
    for c in chunks[1:]:
        k = min(n, len(out), len(c))
        if k > 0:
            fade = np.linspace(0, 1, k, dtype='float32')
            out[-k:] = out[-k:] * (1 - fade) + c[:k] * fade
            starts.append(len(out) - k)
            out = np.concatenate([out, c[k:]])
        else:
            starts.append(len(out))
            out = np.concatenate([out, c])
    return out, starts


def overlay(base, sample, at_sec, sr, gain_db=0.0):
    g = 10 ** (gain_db / 20)
    i = int(at_sec * sr)
    if i >= len(base):
        base = np.concatenate([base, np.zeros(i - len(base) + len(sample), dtype='float32')])
    end = min(len(base), i + len(sample))
    base[i:end] += sample[:end - i] * g
    return base


DICE_RE = __import__('re').compile(r'^(\d+)d(\d+)$', __import__('re').I)


def dice_roll(name, sfx_dir, sr):
    m = DICE_RE.match(name.strip())
    if not m:
        return None
    n, sides = int(m.group(1)), m.group(2)
    one = find_asset(sfx_dir, f'd{sides}', ['.wav', '.mp3', '.m4a', '.flac', '.ogg'])
    if not one:
        return None
    base = load_mono(one, sr)
    rng = np.random.default_rng(n * 1000 + int(sides))
    n = max(1, min(n, 40))
    spread = 0.06 + 0.02 * n
    out = np.zeros(int(len(base) + spread * sr) + 1, dtype='float32')
    for i in range(n):
        start = int(rng.uniform(0, spread) * sr)
        rate = float(rng.uniform(0.94, 1.06))
        idx = np.arange(0, len(base) - 1, rate)
        die = np.interp(idx, np.arange(len(base)), base).astype('float32')
        die *= float(rng.uniform(0.7, 1.0))
        end = min(len(out), start + len(die))
        out[start:end] += die[:end - start]
    peak = float(np.max(np.abs(out))) or 1.0
    return out / peak * min(1.0, 0.6 + 0.04 * n)


_LIB_CACHE = {}


def load_library(folder):
    path = os.path.join(folder, 'library.yaml')
    if path in _LIB_CACHE:
        return _LIB_CACHE[path]
    lib = {}
    if os.path.exists(path):
        import yaml
        raw = yaml.safe_load(open(path, encoding='utf-8')) or {}
        entries = dict(raw.get('sfx') or {}) if 'sfx' in raw else dict(raw)
        for k, v in raw.items():                      # entries added at top level by mistake still count
            if k != 'sfx' and isinstance(v, dict):
                entries.setdefault(k, v)
        for name, ent in entries.items():
            if isinstance(ent, str):
                ent = {'file': ent}
            lib[name.lower()] = ent
            for a in ent.get('aliases', []) or []:
                lib[str(a).lower()] = ent
    _LIB_CACHE[path] = lib
    return lib


def resolve_sfx(folder, name, exts):
    ent = load_library(folder).get(name.strip().lower())
    if ent:
        f = ent.get('file', '')
        p = f if os.path.isabs(f) else os.path.join(folder, f)
        if os.path.exists(p):
            return p, float(ent.get('gain_db', 0) or 0)
        p2 = find_asset(folder, os.path.splitext(f)[0], exts)
        if p2:
            return p2, float(ent.get('gain_db', 0) or 0)
    return find_asset(folder, name, exts), 0.0


RETAKE_EXTS = ['.wav', '.mp3', '.m4a', '.flac']


def find_retake(folder, l):
    """retakes/L###-<key>.ext (matched on <key>, whatever ### says) or a hand-made retakes/L###.ext."""
    from .script import line_key
    key = line_key(l.speaker, l.text)
    if os.path.isdir(folder):
        for fn in os.listdir(folder):
            stem, ext = os.path.splitext(fn)
            if ext.lower() in RETAKE_EXTS and stem.endswith('-' + key):
                return os.path.join(folder, fn)
    return find_asset(folder, f'L{l.src_line:03d}', RETAKE_EXTS)


def find_asset(folder, name, exts):
    for e in exts:
        p = os.path.join(folder, name + e)
        if os.path.exists(p):
            return p
    return None


def mix(lines, segs, take_path, cfg, project, out_dir):
    sr = int(cfg.get('sample_rate', 48000))
    voices = cfg['voices']
    take = load_mono(take_path, sr)
    warnings = []

    seg_of = {l.idx: (s, e) for l, s, e in segs}
    chunks, chunk_lines, tag_pos = [], [], {}
    for l in lines:
        if l.kind == 'dialogue':
            s, e = seg_of[l.idx]
            retake = find_retake(os.path.join(project, 'retakes'), l)
            chunk = load_mono(retake, sr) if retake else take[int(s * sr):int(e * sr)]
            v = voices.get(l.speaker)
            if v is None:
                warnings.append(f'no voice entry for speaker {l.speaker!r} (src line {l.src_line}); used as recorded')
                v = {}
            chunk = apply_fx(chunk, sr, v.get('fx', ''), float(v.get('gain_db', 0) or 0)).astype('float32')
            chunks.append(chunk); chunk_lines.append(l)
        elif l.kind == 'pause':
            try:
                secs = float(l.arg)
            except ValueError:
                warnings.append(f'bad [PAUSE {l.arg}] (src line {l.src_line}); ignored'); continue
            chunks.append(np.zeros(int(secs * sr), dtype='float32')); chunk_lines.append(None)
        else:
            tag_pos[l.idx] = len(chunks)

    mixed, starts = crossfade_concat(chunks, sr, float(cfg.get('crossfade_ms', 25)))
    total = len(mixed) / sr
    starts_sec = [st / sr for st in starts] + [total]

    cues = []
    for l in lines:
        if l.kind == 'dialogue':
            i = chunk_lines.index(l)
            cues.append({'t': round(starts_sec[i], 3), 'end': round(starts_sec[i + 1], 3), 'kind': 'dialogue',
                         'speaker': l.speaker, 'text': l.text, 'src_line': l.src_line})
        elif l.kind != 'pause':
            cues.append({'t': round(starts_sec[tag_pos[l.idx]], 3), 'kind': l.kind, 'arg': l.arg, 'src_line': l.src_line})

    for c in cues:
        if c['kind'] != 'sfx':
            continue
        p, cue_gain = resolve_sfx(os.path.join(project, 'sfx'), c['arg'], ['.wav', '.mp3', '.m4a', '.flac', '.ogg'])
        if p:
            sample = load_mono(p, sr) * (10 ** (cue_gain / 20))
        else:
            sample = dice_roll(c['arg'], os.path.join(project, 'sfx'), sr)
            if sample is None:
                warnings.append(f"sfx {c['arg']!r} not found in sfx/ (src line {c['src_line']}); skipped")
                continue
        mixed = overlay(mixed, sample, c['t'], sr, float(cfg.get('sfx_gain_db', -6)))

    mus = [c for c in cues if c['kind'] == 'music']
    for i, c in enumerate(mus):
        if c['arg'].lower() == 'stop':
            continue
        p = find_asset(os.path.join(project, 'music'), c['arg'], ['.wav', '.mp3', '.m4a', '.flac', '.ogg'])
        if not p:
            warnings.append(f"music {c['arg']!r} not found in music/ (src line {c['src_line']}); skipped")
            continue
        t0 = c['t']
        t1 = mus[i + 1]['t'] if i + 1 < len(mus) else total
        bed = load_mono(p, sr)[:max(0, int((t1 - t0) * sr))]
        fi, fo = int(sr * float(cfg.get('music_fade_in_s', 0.8))), int(sr * float(cfg.get('music_fade_out_s', 2.0)))
        if len(bed) > fi:
            bed[:fi] *= np.linspace(0, 1, fi, dtype='float32')
        if len(bed) > fo:
            bed[-fo:] *= np.linspace(1, 0, fo, dtype='float32')
        mixed = overlay(mixed, bed, t0, sr, float(cfg.get('music_gain_db', -14)))

    peak = float(np.max(np.abs(mixed))) if len(mixed) else 0
    if peak > 0.98:
        mixed = mixed / peak * 0.98
    os.makedirs(out_dir, exist_ok=True)
    wav = os.path.join(out_dir, 'mix.wav')
    sf.write(wav, mixed, sr, subtype='PCM_16')
    ffmpeg(['-i', wav, '-c:a', 'libmp3lame', '-q:a', '2', os.path.join(out_dir, 'mix.mp3')])
    with open(os.path.join(out_dir, 'cues.json'), 'w', encoding='utf-8') as f:
        json.dump({'duration': round(total, 3), 'cues': cues}, f, indent=1)
    return wav, cues, total, warnings
