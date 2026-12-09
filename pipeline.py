#!/usr/bin/env python3
"""One annotated script + one continuous take -> mixed audio, cue sheet, subtitles, slideshow video.

    python3 pipeline.py episode.txt take.wav            # full build into build/<episode>/
    python3 pipeline.py episode.txt take.wav --audio-only
    python3 pipeline.py episode.txt take.wav --model small   # better alignment, slower
    python3 pipeline.py episode.txt take.wav --reuse         # skip transcription if cached
    python3 pipeline.py episode.txt take.wav --backend pocketsphinx   # offline, no model download
    python3 pipeline.py episode.txt take.wav --min-sil 0.55  # shorter line-change pauses in this take

Alignment is two layers: ASR words (whisper / pocketsphinx / words.json) and then silence snapping — every
line boundary moved to the middle of a real pause in the take (--no-snap turns the second layer off).

Project layout (all relative to this file):
    voices.yaml     per-speaker filter chains and ElevenLabs voice IDs
    shots/          <name>.png|jpg   for [CUT name];  shots/overlays/<name>.png for [OVERLAY name]
    sfx/            <name>.wav|mp3   for [SFX name]
    music/          <name>.mp3|wav   for [MUSIC name]
    retakes/        L023.wav         replaces the audio for script line 23 (source line number)
    build/          outputs
"""
import argparse, json, os, sys, time, hashlib
import yaml
from rp import script as S, align as A, mix as M, render as R, project as P

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('script')
    ap.add_argument('take')
    ap.add_argument('--project', default=HERE)
    ap.add_argument('--model', default='base', help='faster-whisper size: tiny/base/small/medium')
    ap.add_argument('--backend', default='whisper', choices=['whisper', 'pocketsphinx', 'words'],
                    help='whisper (default; downloads a model once), pocketsphinx (offline), '
                         'or words (read <take>.words.json: [[word,start,end],...] from any external transcriber)')
    ap.add_argument('--audio-only', action='store_true')
    ap.add_argument('--rhythm', choices=['hold', 'beat', 'speaker'], default=None,
                    help='video cutting: hold = one picture per [CUT]; beat = inserts every --max-hold s; '
                         'speaker = cut to the speaker\'s crop (shots.yaml crops:). Default from project.yaml video:')
    ap.add_argument('--max-hold', type=float, default=None, help='seconds before an insert (beat/speaker)')
    ap.add_argument('--push', type=float, default=None, help='slow zoom per hold, e.g. 0.06; 0 = dead still')
    ap.add_argument('--reuse', action='store_true', help='reuse cached transcription of this take')
    ap.add_argument('--no-snap', action='store_true', help='skip silence snapping; use ASR word times only')
    ap.add_argument('--until', type=int, default=0,
                    help='with --partial: the take ends at this script line number (overrides the guess)')
    ap.add_argument('--partial', action='store_true',
                    help='the take covers only the start of the script: build up to the last line the take contains')
    ap.add_argument('--min-sil', type=float, default=0.9, help='shortest silence that counts as a line change (s)')
    ap.add_argument('--noise-db', type=float, default=-35.0, help='silence threshold for silencedetect (dBFS)')
    a = ap.parse_args()

    name = os.path.splitext(os.path.basename(a.script))[0]
    out_dir = os.path.join(P.build_dir(a.project), name)
    os.makedirs(out_dir, exist_ok=True)
    cfg = yaml.safe_load(open(os.path.join(a.project, 'voices.yaml'), encoding='utf-8'))

    t0 = time.time()
    lines = S.parse(a.script)
    print(f'script: {len(S.dialogue(lines))} dialogue lines, {len(lines)-len(S.dialogue(lines))} tags', file=sys.stderr)

    # transcription cache keyed on take file + backend + model
    h = hashlib.md5(open(a.take, 'rb').read()).hexdigest()[:10]
    cache = os.path.join(P.build_dir(a.project), f'asr-{h}-{a.backend}-{a.model}.json')
    if a.reuse and os.path.exists(cache):
        words = [tuple(w) for w in json.load(open(cache))]
    elif a.backend == 'words':
        words = [tuple(w) for w in json.load(open(os.path.splitext(a.take)[0] + '.words.json'))]
        json.dump(words, open(cache, 'w'))      # so --reuse and conform.py work for this backend too
    elif a.backend == 'pocketsphinx':
        print('aligning with pocketsphinx…', file=sys.stderr)
        words = A.transcribe_pocketsphinx(a.take, lines)
        json.dump(words, open(cache, 'w'))
    else:
        print(f'transcribing with faster-whisper {a.model}…', file=sys.stderr)
        words = A.transcribe(a.take, model_size=a.model)
        json.dump(words, open(cache, 'w'))
    print(f'{len(words)} words in {time.time()-t0:.0f}s', file=sys.stderr)

    report = A.align(lines, words)
    if a.partial:
        hits = getattr(A.align, 'last_hits', {})
        dl = S.dialogue(lines)
        # a line counts as recorded only when it really matched: at least 60% of its words, and all of a short one
        def solid(l):
            h, n = hits.get(l.idx, 0), len(l.words)
            return n > 0 and (h == n if n <= 3 else h >= 0.6 * n)
        if a.until:
            matched = [l for l in dl if l.src_line <= a.until]
        else:
            matched = [l for l in dl if solid(l)]
        if not matched:
            sys.exit('--partial: the take matched nothing in this script (or --until is before the first line)')
        last = matched[-1]
        # keep every item up to the last matched line, plus the non-dialogue tags right after it (its SFX/cut)
        cut = lines.index(last) + 1
        while cut < len(lines) and lines[cut].kind != 'dialogue':
            cut += 1
        dropped = len(dl) - dl.index(last) - 1
        lines = lines[:cut]
        for i, l in enumerate(lines):
            l.idx = i
        print(f'--partial: take ends at src line {last.src_line} ({last.speaker}: {last.text[:40]}…); '
              f'building {len(S.dialogue(lines))} lines, {dropped} not yet recorded', file=sys.stderr)
        report = A.align(lines, words)
    # retakes are keyed by script line number; after the script is edited, old ones point at the wrong lines
    rdir = os.path.join(a.project, 'retakes')
    if os.path.isdir(rdir):
        dl_all = S.dialogue(lines)
        keys = {S.line_key(l.speaker, l.text) for l in dl_all}
        nums = {l.src_line for l in dl_all}
        import re as _re
        stale = []
        for fn in sorted(os.listdir(rdir)):
            m = _re.match(r'L(\d{3,})(?:-([0-9a-f]{6}))?\.', fn)
            if not m:
                continue
            if m.group(2):
                if m.group(2) not in keys:
                    stale.append(fn)       # keyed: the line's words changed or the line is gone
            elif int(m.group(1)) not in nums:
                stale.append(fn)           # bare line number: nothing spoken there any more
        if stale:
            print(f"WARN {len(stale)} retake(s) no longer match any line in this script (the words changed, or an old "
                  f"numbering): {', '.join(stale[:8])}{'…' if len(stale) > 8 else ''} — move them to ..\\candidates "
                  f"and re-run the conversion for those lines", file=sys.stderr)
    if not a.no_snap:
        chunks = A.speech_chunks(a.take, noise_db=a.noise_db, min_sil=a.min_sil)
        n = A.snap_to_chunks(lines, chunks, words, getattr(A.align, 'last_hits', None))
        ndl = len(S.dialogue(lines))
        if n:
            print(f'snapped {n} lines to {len(chunks)} speech chunks (min-sil {a.min_sil}s)', file=sys.stderr)
            report = A.make_report(lines, A.align.last_hits)
        else:
            print(f'snap skipped: {len(chunks)} speech chunks for {ndl} lines — leave longer pauses between lines, '
                  f'or lower --min-sil', file=sys.stderr)
    A.save_report(report, os.path.join(out_dir, 'alignment.json'))
    sr = int(cfg.get('sample_rate', 48000))
    total_in = M.load_mono(a.take, sr).shape[0] / sr
    segs = A.boundaries(lines, total_in)

    wav, cues, total, warnings = M.mix(lines, segs, a.take, cfg, a.project, out_dir)
    print(f'mixed {total:.1f}s -> {wav}', file=sys.stderr)

    if not a.audio_only:
        mp4 = R.render(cues, total, wav, a.project, out_dir, warnings,
                       video={'rhythm': a.rhythm, 'max_hold': a.max_hold, 'push': a.push})
        print(f'video -> {mp4}', file=sys.stderr)

    ex = P.exports_dir(a.project)
    if ex:
        import shutil
        for fn in ('mix.mp3', 'episode.mp4'):
            src = os.path.join(out_dir, fn)
            if os.path.exists(src):
                dst = os.path.join(ex, f'{name}-{time.strftime("%Y%m%d-%H%M")}-{fn}')
                shutil.copy2(src, dst); print(f'exported -> {dst}', file=sys.stderr)
    for w in warnings:
        print('WARN', w, file=sys.stderr)
    print(f'done in {time.time()-t0:.0f}s; outputs in {out_dir}', file=sys.stderr)


if __name__ == '__main__':
    main()
