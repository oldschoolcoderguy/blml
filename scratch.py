#!/usr/bin/env python3
r"""scratch.py — the animatic. Script in, something you can watch and hear out, with nobody recording anything.

    python scratch.py episodes\ep01.blml                      # whole script -> build\ep01-scratch\episode.mp4
    python scratch.py episodes\ep01.blml --until 76           # just the cold open (source line of the title card)
    python scratch.py episodes\ep01.blml --from 80 --to 200   # one scene
    python scratch.py episodes\ep01.blml --silent             # no API: every line is a timed tone, free; check cuts only
    python scratch.py episodes\ep01.blml --estimate           # how many characters would be sent, per speaker; sends nothing

Every dialogue line is read by its speaker's ElevenLabs voice (voices.yaml: eleven_voice, else scratch_voice, else the
scratch: default_voice), joined with a short gap plus the script's [PAUSE] tags, then handed to the normal mixer and
renderer: SFX, music, cards, stamps, shots (placeholders where there is no image yet) all behave exactly as in a real build.

Synthesized lines are cached in build\<ep>-scratch\tts\ by WHO says WHAT (rp.script.line_key), so after you edit three
lines, three lines are synthesized. Change a speaker's voice id and that speaker is re-done. Delete the folder to start over.

Needs ELEVENLABS_API_KEY in the environment (never in a file). The real retakes\ folder is honored: a line you have
already converted plays in its converted voice.
"""
import os, sys, json, time, argparse, shutil
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np, soundfile as sf, yaml
from rp import script as S, align as A, mix as M, render as R, project as P

HERE = os.path.dirname(os.path.abspath(__file__))
TTS_URL = 'https://api.elevenlabs.io/v1/text-to-speech/{voice}'
PCM_SR = 24000                       # pcm_24000 from the API


def tts_bytes(text, voice, model, settings, key):
    import requests
    r = requests.post(TTS_URL.format(voice=voice), params={'output_format': f'pcm_{PCM_SR}'},
                      headers={'xi-api-key': key, 'accept': 'audio/pcm'},
                      json={'text': text, 'model_id': model, 'voice_settings': settings}, timeout=120)
    if r.status_code != 200:
        raise RuntimeError(f'ElevenLabs {r.status_code}: {r.text[:300]}')
    return r.content


def tone_line(words, sr, speaker_seed):
    """--silent: a soft tone per word, pitched per speaker, ~0.38 s a word. Free, and the cuts land where speech would."""
    rng = np.random.default_rng(abs(hash(speaker_seed)) % (2 ** 32))
    f0 = 140 + (abs(hash(speaker_seed)) % 160)
    out = []
    for w in words:
        n = int(sr * (0.22 + 0.04 * min(len(w), 8)))
        t = np.arange(n) / sr
        env = np.minimum(1, np.minimum(t / 0.02, (n / sr - t) / 0.05))
        out.append(0.18 * env * np.sin(2 * np.pi * f0 * (1 + 0.06 * rng.standard_normal()) * t))
        out.append(np.zeros(int(sr * 0.06)))
    return np.concatenate(out).astype('float32') if out else np.zeros(int(sr * 0.3), dtype='float32')


def speaker_voice(speaker, cfg):
    v = (cfg.get('voices') or {}).get(speaker) or {}
    sc = cfg.get('scratch') or {}
    vid = v.get('eleven_voice') or v.get('scratch_voice') or sc.get('default_voice')
    settings = dict(sc.get('voice_settings') or {'stability': 0.5, 'similarity_boost': 0.75, 'style': 0.2,
                                                   'use_speaker_boost': True})
    settings.update(v.get('scratch_settings') or {})
    return vid, settings, v


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('script')
    ap.add_argument('--project', default=HERE)
    ap.add_argument('--until', type=int, default=0, help='stop after this source line')
    ap.add_argument('--from', dest='frm', type=int, default=0, help='start at this source line')
    ap.add_argument('--to', type=int, default=0, help='same as --until')
    ap.add_argument('--silent', action='store_true', help='no API calls: tones instead of voices')
    ap.add_argument('--estimate', action='store_true', help='count characters per speaker and exit')
    ap.add_argument('--gap', type=float, default=None, help='seconds of air between lines (default scratch: gap_s or 0.45)')
    ap.add_argument('--audio-only', action='store_true')
    ap.add_argument('--rhythm', choices=['hold', 'beat', 'speaker'], default=None)
    ap.add_argument('--max-hold', type=float, default=None)
    ap.add_argument('--push', type=float, default=None)
    ap.add_argument('--model', default=None, help='ElevenLabs TTS model (default scratch: model or eleven_turbo_v2_5)')
    a = ap.parse_args()

    cfg = yaml.safe_load(open(os.path.join(a.project, 'voices.yaml'), encoding='utf-8'))
    sc = cfg.get('scratch') or {}
    sr = int(cfg.get('sample_rate', 48000))
    gap = a.gap if a.gap is not None else float(sc.get('gap_s', 0.45))
    model = a.model or sc.get('model') or 'eleven_turbo_v2_5'
    until = a.until or a.to

    name = os.path.splitext(os.path.basename(a.script))[0]
    out_dir = os.path.join(P.build_dir(a.project), f'{name}-scratch')
    tts_dir = os.path.join(out_dir, 'tts')
    os.makedirs(tts_dir, exist_ok=True)

    lines = S.parse(a.script)
    if a.frm or until:
        lines = [l for l in lines if (not a.frm or l.src_line >= a.frm) and (not until or l.src_line <= until)]
        for i, l in enumerate(lines):
            l.idx = i
    dl = S.dialogue(lines)
    if not dl:
        sys.exit('no dialogue in that range')

    # --- what would be sent
    per = {}
    for l in dl:
        per.setdefault(l.speaker, [0, 0])
        per[l.speaker][0] += 1
        per[l.speaker][1] += len(l.text)
    if a.estimate:
        tot = 0
        for spk, (n, ch) in sorted(per.items(), key=lambda kv: -kv[1][1]):
            vid, _, _ = speaker_voice(spk, cfg)
            cached = sum(1 for l in dl if l.speaker == spk and os.path.exists(os.path.join(tts_dir, S.line_key(l.speaker, l.text) + '.wav')))
            print(f'{spk:16s} {n:4d} lines {ch:6d} chars  voice {vid or "NONE"}  cached {cached}/{n}')
            tot += ch
        print(f'{"total":16s} {len(dl):4d} lines {tot:6d} chars')
        return

    key = os.environ.get('ELEVENLABS_API_KEY')
    if not a.silent and not key:
        sys.exit('ELEVENLABS_API_KEY is not set (or use --silent)')

    # --- one wav per line, cached by content key
    t0 = time.time()
    chunks, made, reused = [], 0, 0
    for l in dl:
        k = S.line_key(l.speaker, l.text)
        vid, settings, v = speaker_voice(l.speaker, cfg)
        p = os.path.join(tts_dir, ('silent-' if a.silent else '') + k + ('' if a.silent else '-' + str(vid)[:6]) + '.wav')
        if not os.path.exists(p):
            if a.silent:
                sf.write(p, tone_line(l.words, sr, l.speaker), sr, subtype='PCM_16')
            else:
                if not vid:
                    sys.exit(f'no voice for {l.speaker!r} (src line {l.src_line}): set eleven_voice or scratch_voice in '
                             f'voices.yaml, or scratch: default_voice')
                pcm = tts_bytes(l.text, vid, model, settings, key)
                data = np.frombuffer(pcm, dtype='<i2').astype('float32') / 32768.0
                sf.write(p, data, PCM_SR, subtype='PCM_16')
                print(f'  tts {l.speaker:14s} L{l.src_line:<4d} {len(l.text):4d} chars', file=sys.stderr)
            made += 1
        else:
            reused += 1
        chunk = M.load_mono(p, sr)
        # trim the API's leading/trailing silence so the gap is ours, not theirs
        amp = 10 ** (-45 / 20)
        idx = np.where(np.abs(chunk) > amp)[0]
        if len(idx):
            k0, k1 = max(0, idx[0] - int(0.05 * sr)), min(len(chunk), idx[-1] + int(0.12 * sr))
            chunk = chunk[k0:k1]
        chunks.append(chunk)
    print(f'lines: {made} synthesized, {reused} from cache, {time.time()-t0:.0f}s', file=sys.stderr)

    # --- a synthetic take: lines back to back with `gap` of air; exact boundaries, no alignment needed
    g = np.zeros(int(gap * sr), dtype='float32')
    take, pos = [], 0.0
    for l, c in zip(dl, chunks):
        take.append(g); pos += gap
        l.start = pos
        take.append(c); pos += len(c) / sr
        l.end = pos
    take.append(g)
    take = np.concatenate(take)
    take_path = os.path.join(out_dir, 'take.wav')
    sf.write(take_path, take, sr, subtype='PCM_16')
    total_in = len(take) / sr
    segs = A.boundaries(lines, total_in)

    wav, cues, total, warnings = M.mix(lines, segs, take_path, cfg, a.project, out_dir)
    print(f'mixed {total:.1f}s -> {wav}', file=sys.stderr)
    if not a.audio_only:
        mp4 = R.render(cues, total, wav, a.project, out_dir, warnings,
                       video={'rhythm': a.rhythm, 'max_hold': a.max_hold, 'push': a.push})
        print(f'video -> {mp4}', file=sys.stderr)
    ex = P.exports_dir(a.project)
    if ex:
        for fn in ('mix.mp3', 'episode.mp4'):
            src = os.path.join(out_dir, fn)
            if os.path.exists(src):
                dst = os.path.join(ex, f'{name}-scratch-{time.strftime("%Y%m%d-%H%M")}-{fn}')
                shutil.copy2(src, dst); print(f'exported -> {dst}', file=sys.stderr)
    for w in warnings:
        print('WARN', w, file=sys.stderr)
    print(f'done in {time.time()-t0:.0f}s; outputs in {out_dir}', file=sys.stderr)


if __name__ == '__main__':
    main()
