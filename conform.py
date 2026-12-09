#!/usr/bin/env python3
r"""Conform the script to the take: what did you actually say?

    python conform.py episodes\ep01.blml takes\scene0.wav

Run it after a pipeline build of the same script + take. It reads the alignment the build produced and the
cached transcription of the take, and writes build\<episode>\conform.md: every dialogue line the aligner
flagged (WEAK or MISSING) next to the words it heard in that stretch of the recording, plus any stretch of
speech that matched nothing in the script (ad-libs). Edit the script to match what you said, rebuild with
--reuse (no re-transcription), repeat until nothing is flagged.

It never edits the script. The transcript is machine-heard, so treat it as a prompt for your memory, not
gospel — "fesania" will come out as "fez and ya".
"""
import sys, os, json, hashlib, glob
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rp import project as P

HERE = os.path.dirname(os.path.abspath(__file__))


def load_words(build, take):
    h = hashlib.md5(open(take, 'rb').read()).hexdigest()[:10]
    cands = sorted(glob.glob(os.path.join(build, f'asr-{h}-*.json')), key=os.path.getmtime)
    if not cands:
        sys.exit(f'no cached transcription for {take} in {build} — run pipeline.py on it first')
    return [tuple(w) for w in json.load(open(cands[-1]))]


def heard(words, lo, hi):
    return ' '.join(w for w, s, e in words if s >= lo - 0.15 and e <= hi + 0.15)


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    script, take = sys.argv[1], sys.argv[2]
    ep = os.path.splitext(os.path.basename(script))[0]
    build = P.build_dir(HERE)
    out_dir = os.path.join(build, ep)
    rep_path = os.path.join(out_dir, 'alignment.json')
    if not os.path.exists(rep_path):
        sys.exit(f'{rep_path} not found — run pipeline.py first')
    report = json.load(open(rep_path, encoding='utf-8'))
    words = load_words(build, take)
    total = words[-1][2] if words else 0.0

    # Only lines the take reached count (a --partial build leaves the rest at 0/0 or past the end).
    good = [r for r in report if not r['flag'] and r['end'] > r['start']]
    reached = report[: (report.index(good[-1]) + 1)] if good else []
    flagged = [r for r in reached if r['flag']]

    md = [f'# {ep} — conform sheet\n',
          f'Take `{os.path.basename(take)}`: {total:.1f} s, {len(words)} words heard. '
          f'{len(reached)} script lines reached, {len(flagged)} flagged.\n',
          'For each flagged line: the script text, then what the recording contains in that stretch. '
          'Fix the script, then `pipeline.py … --reuse`.\n']

    # Group consecutive flagged lines into one window (their own times are unreliable).
    i = 0
    while i < len(reached):
        r = reached[i]
        if not r['flag']:
            i += 1
            continue
        j = i
        while j + 1 < len(reached) and reached[j + 1]['flag']:
            j += 1
        prev = reached[i - 1] if i > 0 else None
        nxt = reached[j + 1] if j + 1 < len(reached) else None
        lo = prev['end'] if prev else 0.0
        hi = nxt['start'] if nxt else total
        md.append(f'\n## src {r["src_line"]}' + (f'–{reached[j]["src_line"]}' if j > i else '')
                  + f'  ({lo:.1f}s → {hi:.1f}s)\n')
        for k in range(i, j + 1):
            q = reached[k]
            md.append(f'- **{q["flag"]}** `{q["speaker"]}` ({q["matched"]}): {q["text"]}')
        md.append(f'\n> heard: {heard(words, lo, hi) or "(nothing)"}\n')
        i = j + 1

    # Ad-libs: speech between two good lines that the aligner didn't assign to either.
    extras = []
    for a, b in zip(good, good[1:]):
        if any(r['flag'] for r in reached[reached.index(a) + 1: reached.index(b)]):
            continue  # that stretch is already shown under its flagged line(s)
        gap_words = [w for w, s, e in words if s >= a['end'] + 0.3 and e <= b['start'] - 0.3]
        if len(gap_words) >= 3:
            extras.append((a, b, ' '.join(gap_words)))
    if extras:
        md.append('\n# Unscripted (said, but not in the script)\n')
        for a, b, t in extras:
            md.append(f'- between src {a["src_line"]} ({a["speaker"]}) and src {b["src_line"]} ({b["speaker"]}): '
                      f'_{t}_')
    tail = [w for w, s, e in words if good and s >= good[-1]['end'] + 0.3]
    if len(tail) >= 3:
        md.append(f'\n- after the last matched line (src {good[-1]["src_line"]}): _{" ".join(tail)}_')

    md.append('\n# Full transcript (10 s blocks)\n')
    t = 0.0
    while t < total:
        blk = heard(words, t, t + 10)
        if blk:
            md.append(f'`{t:5.0f}s` {blk}\n')
        t += 10

    p = os.path.join(out_dir, 'conform.md')
    open(p, 'w', encoding='utf-8').write('\n'.join(md))
    print(f'{len(flagged)} flagged lines, {len(extras)} unscripted stretches -> {p}')
    for r in flagged:
        print(f'  {r["flag"]:8} src:{r["src_line"]:4} {r["speaker"]:8} {r["text"][:60]}')


if __name__ == '__main__':
    main()
