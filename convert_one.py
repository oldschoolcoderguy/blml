#!/usr/bin/env python3
"""Audition: run one WAV through one ElevenLabs voice and write the result next to it. No script, no alignment.

    python convert_one.py takes/guest-lines.wav GUEST               # voice from voices.yaml
    python convert_one.py takes/guest-lines.wav --voice <voice_id>  # any voice, e.g. a library candidate
    python convert_one.py takes/guest-lines.wav GUEST --stability 0.5 --style 0.0

Output: takes/guest-lines.GUEST.mp3 (or .<voice_id>.mp3). Files over ~4.5 min are split and re-joined.
Needs ELEVENLABS_API_KEY in the environment.
"""
import sys, os, json, argparse, subprocess, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import yaml
from convert import sts, DEFAULTS, key

HERE = os.path.dirname(os.path.abspath(__file__))


def duration(p):
    out = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', p],
                         capture_output=True, text=True).stdout.strip()
    return float(out or 0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('wav'); ap.add_argument('speaker', nargs='?')
    ap.add_argument('--voice'); ap.add_argument('--stability', type=float); ap.add_argument('--style', type=float)
    ap.add_argument('--similarity', type=float)
    a = ap.parse_args()
    key()
    cfg = yaml.safe_load(open(os.path.join(HERE, 'voices.yaml'), encoding='utf-8'))
    settings = {**DEFAULTS, **(cfg.get('eleven') or {})}
    vid, tag = a.voice, None
    if a.speaker:
        v = (cfg['voices'].get(a.speaker) or {})
        vid = vid or v.get('eleven_voice'); tag = a.speaker
        settings.update(v.get('eleven_settings') or {})
    if not vid:
        sys.exit('no voice: give a speaker with eleven_voice set in voices.yaml, or --voice <id>')
    tag = tag or vid
    for k, arg in (('stability', a.stability), ('style', a.style), ('similarity_boost', a.similarity)):
        if arg is not None:
            settings[k] = arg
    out = os.path.splitext(a.wav)[0] + f'.{tag}.mp3'
    d = duration(a.wav)
    if d <= 270:
        ok = sts(a.wav, out, vid, settings)
    else:
        parts, n = [], int(d // 240) + 1
        with tempfile.TemporaryDirectory() as td:
            for i in range(n):
                p = os.path.join(td, f'p{i:02d}.wav'); q = p.replace('.wav', '.mp3')
                subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-i', a.wav, '-ss', str(i * 240),
                                '-t', '240', p], check=True)
                if not sts(p, q, vid, settings):
                    sys.exit(f'conversion failed on part {i+1}/{n}')
                parts.append(q)
            lst = os.path.join(td, 'c.txt'); open(lst, 'w').write(''.join(f"file '{p}'\n" for p in parts))
            subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'concat', '-safe', '0',
                            '-i', lst, '-c', 'copy', out], check=True)
            ok = True
    print(('wrote ' + out) if ok else 'FAILED')
    print(f"settings: {json.dumps(settings)}")


if __name__ == '__main__':
    main()
