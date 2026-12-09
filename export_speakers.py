#!/usr/bin/env python3
"""Export every line of the aligned take as per-speaker batches for voice conversion (ElevenLabs
speech-to-speech, or anything else that takes a WAV and gives one back).

    python export_speakers.py episodes/ep01.blml takes/ep01.wav [--max-min 4.5] [--gap 1.0] [--clean]

Reads build/<episode>/alignment.json (run pipeline.py first), slices each line out of the take, and writes

    build/<episode>/export/<SPEAKER>-01.wav     the speaker's lines back to back with `gap` seconds of silence
    build/<episode>/export/<SPEAKER>-02.wav     ... next batch when the first would exceed --max-min
    build/<episode>/export/manifest.json        which lines are in which file, and where (for import_converted.py)

Then convert.py sends each file through its character's voice (or do it by hand in the ElevenLabs site and save
the results under build/<episode>/converted/ with the SAME names), and import_converted.py splits them back into
retakes/L###.wav. The next pipeline run uses them automatically.

--clean runs each slice through the cleanup chain in voices.yaml (`cleanup:` key) before export, so the voice
tool gets a dry, denoised signal. Default chain: ffmpeg afftdn (noise) + highpass + loudnorm.
"""
import sys, os, json, argparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rp import project as P
import yaml
from rp.mix import load_mono, ffmpeg
import numpy as np, soundfile as sf

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CLEAN = "afftdn=nf=-28:nr=12,highpass=f=80,loudnorm=I=-18:TP=-2:LRA=9"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('script'); ap.add_argument('take')
    ap.add_argument('--max-min', type=float, default=4.5, help='max minutes per exported file (ElevenLabs STS limit is 5)')
    ap.add_argument('--gap', type=float, default=1.0, help='seconds of silence between lines in a batch')
    ap.add_argument('--clean', action='store_true', help='denoise/level each slice before export')
    ap.add_argument('--pad', type=float, default=0.15, help='seconds kept on each side of a line')
    ap.add_argument('--only', default='', help='comma-separated speakers to export')
    a = ap.parse_args()
    ep = os.path.splitext(os.path.basename(a.script))[0]
    bdir = os.path.join(P.build_dir(HERE), ep)
    rep_path = os.path.join(bdir, 'alignment.json')
    if not os.path.exists(rep_path):
        sys.exit(f'no {rep_path} — run pipeline.py first')
    rep = json.load(open(rep_path, encoding='utf-8'))
    cfg = yaml.safe_load(open(os.path.join(HERE, 'voices.yaml'), encoding='utf-8'))
    clean_chain = cfg.get('cleanup', DEFAULT_CLEAN)
    sr = int(cfg.get('sample_rate', 48000))
    take = load_mono(a.take, sr)
    out = os.path.join(bdir, 'export'); os.makedirs(out, exist_ok=True)
    tmpd = os.path.join(out, '_slices'); os.makedirs(tmpd, exist_ok=True)
    only = {s.strip() for s in a.only.split(',') if s.strip()}

    by = {}
    for r in rep:
        if only and r['speaker'] not in only:
            continue
        by.setdefault(r['speaker'], []).append(r)

    manifest = {'episode': ep, 'take': os.path.abspath(a.take), 'sample_rate': sr, 'gap': a.gap, 'files': {}}
    gap = np.zeros(int(a.gap * sr), dtype=np.float32)
    for spk, rows in by.items():
        batches, cur, cur_len = [], [], 0.0
        for r in rows:
            s = max(0.0, r['start'] - a.pad); e = min(len(take) / sr, r['end'] + a.pad)
            seg = take[int(s * sr):int(e * sr)]
            if a.clean and len(seg) > sr // 10:
                p = os.path.join(tmpd, f"L{r['src_line']:03d}.wav"); q = p.replace('.wav', '.clean.wav')
                sf.write(p, seg, sr)
                ffmpeg(['-i', p, '-af', clean_chain, '-ar', str(sr), q])
                seg, _ = sf.read(q, dtype='float32')
            dur = len(seg) / sr + a.gap
            if cur and cur_len + dur > a.max_min * 60:
                batches.append(cur); cur, cur_len = [], 0.0
            cur.append((r, seg)); cur_len += dur
        if cur:
            batches.append(cur)
        for bi, batch in enumerate(batches, 1):
            name = f"{spk.replace(' ', '_')}-{bi:02d}.wav"
            pieces, t, entries = [], 0.0, []
            for r, seg in batch:
                entries.append({'src_line': r['src_line'], 'offset': round(t, 3), 'length': round(len(seg) / sr, 3),
                                'text': r['text']})
                pieces.append(seg); pieces.append(gap)
                t += len(seg) / sr + a.gap
            sf.write(os.path.join(out, name), np.concatenate(pieces), sr)
            manifest['files'][name] = {'speaker': spk, 'lines': entries, 'duration': round(t, 3)}
            print(f"{name:24} {spk:12} {len(entries):3d} lines  {t/60:4.1f} min")
    json.dump(manifest, open(os.path.join(out, 'manifest.json'), 'w', encoding='utf-8'), indent=2)
    print(f"\nmanifest -> {os.path.relpath(os.path.join(out, 'manifest.json'), HERE)}")
    print(f"next: python convert.py {a.script}   (or convert by hand into build/{ep}/converted/ with the same names)")
    print(f"then: python import_converted.py {a.script}")


if __name__ == '__main__':
    main()
