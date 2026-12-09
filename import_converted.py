#!/usr/bin/env python3
"""Split converted speaker batches back into per-line retakes.

    python import_converted.py episodes/ep01.blml [--tolerance 1.5] [--no-trim]

Reads build/<episode>/export/manifest.json and, for every batch file that has a converted twin in
build/<episode>/converted/ (same basename, .wav or .mp3), cuts each line out at the manifest offsets, trims the
leading/trailing silence, and writes retakes/L###.wav. The next pipeline run (--reuse) uses the retakes in place
of the original slices — nothing is re-aligned.

Voice conversion sometimes returns audio a little longer or shorter than it was sent. If a converted file's length
differs from the exported one by more than --tolerance seconds (scaled per minute), offsets are rescaled
proportionally and a WARN is printed: check those lines by ear.
"""
import sys, os, json, argparse, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rp import project as P, script as S
import numpy as np, soundfile as sf

HERE = os.path.dirname(os.path.abspath(__file__))


def read_any(path):
    """Any audio -> (float32 mono, sr); mp3 via ffmpeg."""
    if path.lower().endswith('.wav'):
        audio, sr = sf.read(path, dtype='float32')
    else:
        tmp = path + '.tmp.wav'
        subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-i', path, '-ac', '1', tmp], check=True)
        audio, sr = sf.read(tmp, dtype='float32'); os.remove(tmp)
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    return audio, sr


def trim(seg, sr, thresh_db=-45.0, keep=0.06):
    """Cut leading/trailing silence below thresh_db, keeping `keep` seconds of room on each side."""
    if len(seg) == 0:
        return seg
    amp = 10 ** (thresh_db / 20)
    idx = np.where(np.abs(seg) > amp)[0]
    if len(idx) == 0:
        return seg
    k = int(keep * sr)
    a, b = max(0, idx[0] - k), min(len(seg), idx[-1] + k)
    return seg[a:b]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('script')
    ap.add_argument('--tolerance', type=float, default=1.5, help='seconds of length drift per minute before rescaling')
    ap.add_argument('--no-trim', action='store_true', help='keep the silence around each line')
    ap.add_argument('--only', default='', help='comma-separated speakers to import')
    a = ap.parse_args()
    ep = os.path.splitext(os.path.basename(a.script))[0]
    bdir = os.path.join(P.build_dir(HERE), ep)
    man = json.load(open(os.path.join(bdir, 'export', 'manifest.json'), encoding='utf-8'))
    cdir = os.path.join(bdir, 'converted')
    rdir = os.path.join(HERE, 'retakes'); os.makedirs(rdir, exist_ok=True)
    only = {s.strip() for s in a.only.split(',') if s.strip()}
    n_lines = n_missing = 0
    for name, info in man['files'].items():
        if only and info['speaker'] not in only:
            continue
        stem = os.path.splitext(name)[0]
        cands = [f for f in (os.listdir(cdir) if os.path.isdir(cdir) else []) if os.path.splitext(f)[0] == stem]
        if not cands:
            print(f"missing: converted/{stem}.(wav|mp3)  [{info['speaker']}]"); n_missing += 1; continue
        src = os.path.join(cdir, sorted(cands)[0])
        audio, sr = read_any(src)
        got = len(audio) / sr; exp = info['duration']
        scale = got / exp if exp else 1.0
        if abs(got - exp) > a.tolerance * max(1.0, exp / 60):
            print(f"WARN {name}: length {got:.2f}s vs exported {exp:.2f}s — rescaling offsets x{scale:.4f}; check by ear")
        else:
            scale = 1.0
        for e in info['lines']:
            s = int(e['offset'] * scale * sr); t = int((e['offset'] + e['length']) * scale * sr)
            seg = audio[s:min(t, len(audio))]
            if not a.no_trim:
                seg = trim(seg, sr)
            if len(seg) < sr // 20:
                print(f"  WARN L{e['src_line']:03d}: converted slice is empty; skipped"); continue
            sf.write(os.path.join(rdir, f"L{e['src_line']:03d}-{S.line_key(info['speaker'], e['text'])}.wav"), seg, sr)
            n_lines += 1
        print(f"{name:24} {info['speaker']:12} {len(info['lines']):3d} lines -> retakes/")
    print(f"\n{n_lines} retakes written, {n_missing} batches still unconverted")
    if n_lines:
        print(f"next: python pipeline.py {a.script} <take.wav> --reuse")


if __name__ == '__main__':
    main()
