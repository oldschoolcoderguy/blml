#!/usr/bin/env python3
"""One annotated script + one continuous VIDEO take -> finished vertical clips, one per [VARIANT].

    python clip.py episodes/OU_F01.blml takes/OU_F01.mp4                 # full build into build/OU_F01/
    python clip.py episodes/OU_F01.blml takes/OU_F01.mp4 --audio takes/OU_F01.wav   # separate mic; synced automatically
    python clip.py ... --reuse                 # skip transcription (cached per take), seconds per rebuild
    python clip.py ... --only H2               # build one variant
    python clip.py ... --rev 2                 # file names end _rev2
    python clip.py ... --min-sil 0.55          # line-change pauses in this take were shorter than 0.9 s
    python clip.py ... --backend pocketsphinx  # offline alignment, no model download

Recording rules are the radioplay's: one take, in script order, a full second of silence at every line change,
say a flubbed line again. Each line is trimmed to its speech and the gaps are closed to [FORMAT tighten=] seconds.
Outputs: <script>_<variant>_rev<N>.mp4 (+ .srt, .ass), alignment.json, clips.json. See SYNTAX in rp/script.py.
"""
import argparse, hashlib, json, os, shutil, sys, time
from rp import script as S, align as A, mix as M, project as P, vrender as V

HERE = os.path.dirname(os.path.abspath(__file__))
SR = 48000


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('script')
    ap.add_argument('take', help='the video take (mp4/mov), all variants and the body in script order')
    ap.add_argument('--audio', help='separate microphone recording of the same take; synced to the camera sound')
    ap.add_argument('--project', default=HERE)
    ap.add_argument('--model', default='base', help='faster-whisper size: tiny/base/small/medium')
    ap.add_argument('--backend', default='whisper', choices=['whisper', 'pocketsphinx', 'words'])
    ap.add_argument('--reuse', action='store_true', help='reuse cached transcription of this take')
    ap.add_argument('--no-snap', action='store_true')
    ap.add_argument('--min-sil', type=float, default=0.9, help='shortest silence that counts as a line change (s)')
    ap.add_argument('--noise-db', type=float, default=-35.0)
    ap.add_argument('--only', help='build only this variant')
    ap.add_argument('--rev', type=int, default=1)
    ap.add_argument('--tighten', type=float, default=None, help='override [FORMAT tighten=]: gap kept between lines (s)')
    ap.add_argument('--no-captions', action='store_true')
    ap.add_argument('--lead', type=float, default=0.2,
                    help='seconds kept before a line\'s first word when other speech is close; lower it to cut mouth noise')
    ap.add_argument('--font', default='Arial')
    a = ap.parse_args()

    t0 = time.time()
    name = os.path.splitext(os.path.basename(a.script))[0]
    out_dir = os.path.join(P.build_dir(a.project), name)
    os.makedirs(out_dir, exist_ok=True)
    lines = S.parse(a.script)
    V.normalise_script(lines)      # 'forty-two' and '42' are the same thing said aloud
    fmt = V.parse_format(lines)
    if a.tighten is not None:
        fmt['tighten'] = a.tighten
    if a.no_captions:
        fmt['captions'] = False
    warnings = []

    # sound: the camera's own track, or a separate recording put on the camera's timeline
    cam = os.path.join(out_dir, 'cam.wav')
    M.ffmpeg(['-i', a.take, '-vn', '-ac', '1', '-ar', str(SR), '-c:a', 'pcm_s16le', cam])
    audio = cam
    if a.audio:
        off, peak = V.sync_offset(cam, a.audio)
        audio = os.path.join(out_dir, 'take.wav')
        V.conform_external(a.audio, off, audio, SR)
        print(f'synced {os.path.basename(a.audio)} to the camera: offset {off:+.3f}s (match {peak:.2f})', file=sys.stderr)
        if peak < 0.15:
            warnings.append(f'weak sync match ({peak:.2f}) between camera sound and {os.path.basename(a.audio)}: '
                            f'check lip sync; a clap at the start of the take fixes this')

    # words (cached per take + backend + model, same scheme as pipeline.py)
    # a take with no sound cannot be aligned: say so now instead of guessing every line
    import numpy as np
    level = M.load_mono(audio, 16000)
    peak = float(np.max(np.abs(level))) if len(level) else 0.0
    peak_db = 20 * np.log10(peak) if peak > 0 else -120.0
    if peak_db < -40:
        sys.exit(f'The sound in {os.path.basename(a.audio or a.take)} is silent or nearly so (peak {peak_db:.0f} dB). '
                 f'Play the file: if you cannot hear yourself, the microphone was muted or the wrong device was '
                 f'recorded. Nothing was built.')
    if peak_db < -20:
        warnings.append(f'the take is quiet (peak {peak_db:.0f} dB); recognition may suffer. Aim for peaks near -6 dB')

    # keyed on the take file itself, like pipeline.py, so conform.py finds this transcription
    h = hashlib.md5(open(a.take, 'rb').read()).hexdigest()[:10]
    cache = os.path.join(P.build_dir(a.project), f'asr-{h}-{a.backend}-{a.model}.json')
    if a.reuse and os.path.exists(cache):
        words = [tuple(w) for w in json.load(open(cache))]
    elif a.backend == 'words':
        words = [tuple(w) for w in json.load(open(os.path.splitext(a.take)[0] + '.words.json'))]
        json.dump(words, open(cache, 'w'))
    elif a.backend == 'pocketsphinx':
        words = A.transcribe_pocketsphinx(audio, lines); json.dump(words, open(cache, 'w'))
    else:
        print(f'transcribing with faster-whisper {a.model}…', file=sys.stderr)
        words = A.transcribe(audio, model_size=a.model); json.dump(words, open(cache, 'w'))

    if not words:
        sys.exit('The recogniser heard no words in this take. Play the file and check the sound. Nothing was built.')
    words = V.normalise_words(words)
    report = A.align(lines, words)
    hits = getattr(A.align, 'last_hits', {})
    # each line's last good reading in the transcript, taken before snapping widens lines to whole pauses
    word_ext = V.word_extents(S.dialogue(lines), words)
    if not a.no_snap:
        chunks = A.speech_chunks(audio, noise_db=a.noise_db, min_sil=a.min_sil)
        if A.snap_to_chunks(lines, chunks, words, hits):
            report = A.make_report(lines, hits)
        else:
            print(f'snap skipped: {len(chunks)} speech chunks for {len(S.dialogue(lines))} lines — leave longer '
                  f'pauses between lines, or lower --min-sil', file=sys.stderr)
    A.save_report(report, os.path.join(out_dir, 'alignment.json'))

    total_in = M.load_mono(audio, SR).shape[0] / SR
    segs = A.boundaries(lines, total_in)
    fine = A.speech_chunks(audio, noise_db=a.noise_db, min_sil=0.12)
    extents, how = V.speech_extents(lines, segs, fine, word_ext, pad=fmt['tighten'] / 2, lead=a.lead)
    absent = [l for l in S.dialogue(lines) if how.get(l.idx) == 'absent']
    if absent:
        print(f'{len(absent)} line(s) are NOT IN THE TAKE (nothing was said there) and are left out of the clips:', file=sys.stderr)
        for l in absent:
            print(f'  ABSENT   src:{l.src_line:4}  {l.text[:60]}', file=sys.stderr)
    guessed = [l for l in S.dialogue(lines) if how.get(l.idx) == 'pauses']
    if guessed:
        print(f'{len(guessed)} of {len(S.dialogue(lines))} lines were not recognised and were placed by pauses alone — '
              f'check these in the clips (run conform.py to see what was said there):', file=sys.stderr)
        for l in guessed:
            print(f'  GUESSED  src:{l.src_line:4}  {l.text[:60]}', file=sys.stderr)

    head, variants, body = V.sections(lines)
    if not variants:
        variants = [('', [])]
    built = []
    for vname, vlines in variants:
        if a.only and vname != a.only:
            continue
        out_name = f'{name}_{vname}_rev{a.rev}' if vname else f'{name}_rev{a.rev}'
        psegs, stamps, total, w = V.plan(head + vlines + body, extents)
        warnings += [x for x in w if x not in warnings]
        if not psegs:
            warnings.append(f'variant {vname!r} has no dialogue; skipped'); continue
        mp4 = V.render_clip(out_name, psegs, stamps, total, a.take, audio, a.project, out_dir, fmt, warnings, a.font)
        built.append({'file': os.path.basename(mp4), 'variant': vname, 'seconds': round(total, 2),
                      'lines': [{'src_line': s['line'].src_line, 't': round(s['t'], 3), 'take_in': round(s['src'][0], 3),
                                 'take_out': round(s['src'][1], 3), 'placed_by': how.get(s['line'].idx),
                                 'text': s['line'].text} for s in psegs]})
        print(f'{os.path.basename(mp4)}: {total:.1f}s, {len(psegs)} lines', file=sys.stderr)
    json.dump(built, open(os.path.join(out_dir, 'clips.json'), 'w', encoding='utf-8'), indent=1)

    ex = P.exports_dir(a.project)
    if ex:
        for b in built:
            shutil.copy2(os.path.join(out_dir, b['file']), os.path.join(ex, b['file']))
    for w in warnings:
        print('WARN', w, file=sys.stderr)
    print(f'done in {time.time() - t0:.0f}s; outputs in {out_dir}', file=sys.stderr)


if __name__ == '__main__':
    main()
