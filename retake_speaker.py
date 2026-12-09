#!/usr/bin/env python3
r"""One speaker records all of their lines in one take -> per-line retakes the pipeline picks up automatically.

    python retake_speaker.py episodes\ep01.blml GUEST takes\guest.wav
    python retake_speaker.py episodes\ep01.blml GUEST takes\guest.wav --from 100 --to 200   # a slice of the script
    python retake_speaker.py episodes\ep01.blml GUEST takes\guest.wav --backend pocketsphinx
    python retake_speaker.py episodes\ep01.blml GUEST takes\guest.wav --dry-run             # align, report, write nothing

How to record: the speaker reads ONLY their lines, in script order, with a full second of silence between lines
(and shorter pauses inside a line than between lines). Flubbed one? Say it again; the last full reading wins.
Lines they skipped are fine — they're reported and left alone.

Writes retakes\L###.wav (### = the script's source line number) with a little room on each side, and prints a table.
Then rebuild:  python pipeline.py episodes\ep01.blml takes\ep01.wav --reuse
The read sheet for a speaker:  python retake_speaker.py episodes\ep01.blml GUEST --sheet > takes\guest-lines.txt
"""
import sys, os, json, argparse, hashlib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np, soundfile as sf
from rp import script as S, align as A, project as P
from rp.mix import load_mono

HERE = os.path.dirname(os.path.abspath(__file__))


def trim(seg, sr, thresh_db=-45.0, keep=0.12):
    """Cut leading/trailing silence below thresh_db, keeping `keep` seconds of room on each side."""
    if len(seg) == 0:
        return seg
    amp = 10 ** (thresh_db / 20)
    idx = np.where(np.abs(seg) > amp)[0]
    if len(idx) == 0:
        return seg
    k = int(keep * sr)
    return seg[max(0, idx[0] - k):min(len(seg), idx[-1] + k)]


def snap_with_skips(lines, chunks, hits, skip_cost=2.5):
    """Like align.snap_to_chunks, but a line may be assigned NO chunk (the speaker skipped it). Each line takes a
    contiguous run of >=1 chunks or is skipped; every chunk must be used. Cost: |run - expected|/expected per line,
    an anchor penalty when the ASR heard the line somewhere else, and skip_cost to skip (x3 if the ASR heard it).
    Returns (lines_that_were_found_with_times_set, 'silence-snapped') or (None, None)."""
    n, m = len(lines), len(chunks)
    if n == 0 or m == 0:
        return None, None
    speech = sum(e - s for s, e in chunks)
    words = sum(max(1, len(l.words)) for l in lines) or 1
    spw = speech / words
    exp = [max(0.25, max(1, len(l.words)) * spw) for l in lines]
    anc = [((l.start + l.end) / 2) if (l.start is not None and hits.get(l.idx, 0) > 0) else None for l in lines]
    INF = float('inf')
    dp = [[INF] * (m + 1) for _ in range(n + 1)]
    back = [[None] * (m + 1) for _ in range(n + 1)]
    dp[0][0] = 0.0
    for i in range(1, n + 1):
        for k in range(0, m + 1):
            best, bb = INF, None
            # skip line i
            c = dp[i - 1][k] + skip_cost * (3.0 if hits.get(lines[i - 1].idx, 0) > 0 else 1.0)
            if c < best:
                best, bb = c, ('skip', k)
            # assign chunks j..k-1
            for j in range(0, k):
                prev = dp[i - 1][j]
                if prev == INF:
                    continue
                rs, re_ = chunks[j][0], chunks[k - 1][1]
                dur = re_ - rs
                c = prev + abs(dur - exp[i - 1]) / exp[i - 1]
                if anc[i - 1] is not None and not (rs - 0.3 <= anc[i - 1] <= re_ + 0.3):
                    c += 1.0 + min(3.0, abs(anc[i - 1] - (rs + re_) / 2) / max(1.0, exp[i - 1]))
                if c < best:
                    best, bb = c, ('run', j)
            dp[i][k], back[i][k] = best, bb
    if dp[n][m] == INF:
        return None, None
    found = []
    k = m
    for i in range(n, 0, -1):
        kind, j = back[i][k]
        if kind == 'run':
            lines[i - 1].start, lines[i - 1].end = chunks[j][0], chunks[k - 1][1]
            found.append(lines[i - 1])
            k = j
        else:
            lines[i - 1].start = lines[i - 1].end = None
    found.reverse()
    for a_, b_ in zip(found, found[1:]):
        if b_.start > a_.end:
            mid = (a_.end + b_.start) / 2
            a_.end = b_.start = mid
    return found, 'silence-snapped'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('script'); ap.add_argument('speaker'); ap.add_argument('take', nargs='?')
    ap.add_argument('--from', dest='lo', type=int, default=0, help='first source line to include')
    ap.add_argument('--to', dest='hi', type=int, default=10**9, help='last source line to include')
    ap.add_argument('--backend', default='whisper', choices=['whisper', 'pocketsphinx', 'words'])
    ap.add_argument('--model', default='base')
    ap.add_argument('--min-sil', type=float, default=0.9)
    ap.add_argument('--noise-db', type=float, default=-35.0)
    ap.add_argument('--pad', type=float, default=0.12, help='seconds of room kept on each side of a line')
    ap.add_argument('--sheet', action='store_true', help='print the read sheet for this speaker and exit')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--project', default=HERE)
    a = ap.parse_args()

    spk = a.speaker.strip().upper()
    all_lines = S.parse(a.script)
    mine = [l for l in S.dialogue(all_lines) if l.speaker.upper() == spk and a.lo <= l.src_line <= a.hi]
    if not mine:
        sys.exit(f'no lines for speaker {spk!r} in {a.script}')
    if a.sheet or not a.take:
        print(f'# {spk} — {len(mine)} lines, in order. One second of silence between lines. Flub it? Just say it again.')
        for l in mine:
            print(f'{l.src_line:4d}  {l.text}')
        return

    # a private script of only this speaker's lines, in order (idx renumbered for the aligner)
    lines = []
    for i, l in enumerate(mine):
        lines.append(S.Line(kind='dialogue', idx=i, src_line=l.src_line, speaker=l.speaker, text=l.text, words=list(l.words)))

    h = hashlib.md5(open(a.take, 'rb').read()).hexdigest()[:10]
    cache = os.path.join(P.build_dir(a.project), f'asr-{h}-{a.backend}-{a.model}.json')
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    if os.path.exists(cache):
        words = [tuple(w) for w in json.load(open(cache))]
    elif a.backend == 'words':
        words = [tuple(w) for w in json.load(open(os.path.splitext(a.take)[0] + '.words.json'))]
    elif a.backend == 'pocketsphinx':
        words = A.transcribe_pocketsphinx(a.take, lines)
        json.dump(words, open(cache, 'w'))
    else:
        print(f'transcribing with faster-whisper {a.model}…', file=sys.stderr)
        words = A.transcribe(a.take, model_size=a.model)
        json.dump(words, open(cache, 'w'))

    A.align(lines, words)
    hits = A.align.last_hits
    chunks = A.speech_chunks(a.take, noise_db=a.noise_db, min_sil=a.min_sil)
    use, how = snap_with_skips(lines, chunks, hits)
    if use is None:
        print(f'warning: could not match {len(chunks)} speech chunks to {len(lines)} lines — using ASR times only; '
              f'check boundaries by ear, or re-record with longer pauses between lines', file=sys.stderr)
        use, how = lines, 'ASR-only'

    sr = 48000
    audio = load_mono(a.take, sr)
    total = len(audio) / sr
    rdir = os.path.join(a.project, 'retakes'); os.makedirs(rdir, exist_ok=True)
    print(f'{spk}: {len(use)} of {len(mine)} lines found in the take ({how})')
    print(f'{"src":>5} {"start":>7} {"end":>7}  {"hits":>6}  text')
    written = 0
    for i, l in enumerate(use):
        s = max(0.0, l.start - a.pad); e = min(total, l.end + a.pad)
        # don't eat into the neighbours
        if i > 0: s = max(s, use[i - 1].end)
        if i < len(use) - 1: e = min(e, use[i + 1].start)
        n = len(l.words); hh = hits.get(l.idx, 0)
        flag = '' if n and hh / n >= 0.6 else ('MISSING' if hh == 0 else 'WEAK')
        print(f'{l.src_line:5d} {s:7.2f} {e:7.2f}  {hh:>2}/{n:<3} {flag:7} {l.text[:60]}')
        if not a.dry_run:
            seg = trim(audio[int(s * sr):int(e * sr)], sr, keep=a.pad)
            sf.write(os.path.join(rdir, f'L{l.src_line:03d}-{S.line_key(l.speaker, l.text)}.wav'), seg, sr)
            written += 1
    skipped = [l.src_line for l in mine if l.src_line not in {u.src_line for u in use}]
    if skipped:
        print(f'not in the take (left alone): {", ".join(map(str, skipped))}')
    if a.dry_run:
        print('dry run — nothing written')
    else:
        print(f'wrote {written} retakes to retakes\\ ; rebuild with: python pipeline.py {a.script} <take> --reuse')


if __name__ == '__main__':
    main()
