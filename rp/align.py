"""Alignment of one continuous take to the script, in two layers.

Layer 1 — words. Transcribe once with word timestamps (whisper, or pocketsphinx offline, or an external
    words.json), then align the transcript's word list to the script's word list (longest-common-subsequence).
    Each dialogue line's start/end is its first/last matched word. Lines with nothing matched are
    interpolated between their neighbours and flagged.

Layer 2 — silences. ASR word times are sloppy on short lines ("Probably." / "Close enough.") and the
    interpolation is only a guess. But the take has a structure the ASR doesn't need to hear: you leave a
    beat of silence at every line change. `speech_chunks()` finds every stretch of speech between silences
    (ffmpeg silencedetect) and `snap_to_chunks()` assigns script lines to contiguous runs of chunks by dynamic
    programming — expected duration from word count, ASR times as soft anchors — and sets every boundary to
    the middle of a real silence. This is the layer that makes the cut points land where your breath was.

Recording rule that makes layer 2 work: pauses BETWEEN lines are longer than pauses INSIDE a line.
"""
import difflib, json, sys, re, subprocess
from .script import norm_words, dialogue


# ----------------------------------------------------------------------------- layer 1: words

def transcribe(wav, model_size='base', language='en', device='cpu'):
    from faster_whisper import WhisperModel
    model = WhisperModel(model_size, device=device, compute_type='int8')
    segments, info = model.transcribe(wav, language=language, word_timestamps=True,
                                      vad_filter=False, beam_size=5,
                                      condition_on_previous_text=False)
    words = []
    for seg in segments:
        for w in seg.words or []:
            for tok in norm_words(w.word):
                words.append((tok, float(w.start), float(w.end)))
    return words


def _wav16k(wav):
    import tempfile
    with tempfile.NamedTemporaryFile(suffix='.wav', delete=False) as t:
        tmp = t.name
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-i', wav,
                    '-ac', '1', '-ar', '16000', '-c:a', 'pcm_s16le', tmp], check=True)
    return tmp


def transcribe_pocketsphinx(wav, lines):
    """Offline, bundled model, no downloads. Tries true forced alignment first (the script's words as the
    only allowed sequence); when the decoder can't produce an alignment for a long take — it often returns
    None past a couple of minutes — it falls back to a chunked free decode with word timings, which the LCS
    in align() then matches against the script. Words missing from CMUdict get a pronunciation from
    espeak-ng (rp/g2p.py), so Fesanian names don't break it."""
    import os
    from pocketsphinx import Decoder
    from .g2p import pronounce
    tmp = _wav16k(wav)
    data = open(tmp, 'rb').read()[44:]
    os.unlink(tmp)
    tokens = [w for l in dialogue(lines) for w in l.words]
    unknown = set()

    def add_oov(dec):
        """Give out-of-dictionary words a pronunciation via espeak-ng; if espeak isn't installed, remember
        them so forced alignment can simply skip them (the LCS in align() copes with missing words)."""
        for w in dict.fromkeys(tokens):
            if dec.lookup_word(w) is None:
                try:
                    ph = pronounce(w)
                except Exception:
                    ph = ''
                if ph:
                    dec.add_word(w, ph, True)
                else:
                    unknown.add(w)
        if unknown:
            print(f'pocketsphinx: {len(unknown)} words not in the dictionary and no espeak-ng to spell them '
                  f'({", ".join(sorted(unknown)[:8])}{"…" if len(unknown) > 8 else ""}); skipping them in the alignment. '
                  f'Install espeak-ng (winget install eSpeak-NG.eSpeak-NG) or use --backend whisper.', file=sys.stderr)

    # 1. forced alignment
    try:
        d = Decoder(samprate=16000, lm=None)
        add_oov(d)
        d.set_align_text(' '.join(w for w in tokens if w not in unknown))
        d.start_utt(); d.process_raw(data, full_utt=True); d.end_utt()
        al = d.get_alignment()
        if al is not None:
            words = []
            for w in al.words():
                if w.name.startswith('<') or w.name.startswith('['):
                    continue
                words.append((w.name, w.start / 100.0, (w.start + w.duration) / 100.0))
            if words:
                return words
    except Exception as e:
        print(f'pocketsphinx forced alignment failed ({e}); falling back to free decode', file=sys.stderr)

    # 2. chunked free decode (30 s windows, 1 s overlap) with the default LM + OOV words added
    d = Decoder(samprate=16000)
    add_oov(d)
    words = []
    step, win = 29 * 16000 * 2, 30 * 16000 * 2
    for off in range(0, len(data), step):
        buf = data[off:off + win]
        d.start_utt(); d.process_raw(buf, full_utt=True); d.end_utt()
        base = off / (16000 * 2)
        for seg in d.seg():
            if seg.word.startswith('<') or seg.word.startswith('['):
                continue
            for tok in norm_words(seg.word):
                s, e = base + seg.start_frame / 100.0, base + seg.end_frame / 100.0
                if words and s < words[-1][2] - 0.05:
                    continue   # overlap region: keep the first window's words
                words.append((tok, s, e))
    return words


def align(lines, asr_words, min_gap=0.0):
    dlg = dialogue(lines)
    script_tokens, owner = [], []
    for l in dlg:
        for w in l.words:
            script_tokens.append(w)
            owner.append(l.idx)
    asr_tokens = [w for w, _, _ in asr_words]

    sm = difflib.SequenceMatcher(a=script_tokens, b=asr_tokens, autojunk=False)
    matched = {}      # line idx -> list of (start, end)
    hits = {l.idx: 0 for l in dlg}
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != 'equal':
            continue
        for k in range(i2 - i1):
            li = owner[i1 + k]
            _, s, e = asr_words[j1 + k]
            matched.setdefault(li, []).append((s, e))
            hits[li] += 1

    by_idx = {l.idx: l for l in lines}
    for li, spans in matched.items():
        l = by_idx[li]
        l.start = min(s for s, _ in spans)
        l.end = max(e for _, e in spans)

    # second pass: if a line was read more than once (a flub, then the real take), the global alignment may
    # have grabbed the first reading. Look in the region between this line's neighbours for the LAST good one.
    for i, l in enumerate(dlg):
        n = len(l.words)
        if n == 0:
            continue
        lo_t = next((dlg[j].end for j in range(i - 1, -1, -1) if dlg[j].end is not None), 0.0)
        hi_t = next((dlg[j].start for j in range(i + 1, len(dlg)) if dlg[j].start is not None), 1e9)
        region = [k for k, (_, s, e) in enumerate(asr_words) if s >= lo_t - 0.2 and e <= hi_t + 0.2]
        if len(region) < max(2, n // 2):
            continue
        best = None   # (ratio, k0, k1)
        for w in range(max(1, n - 2), n + 3):
            for a0 in range(0, max(1, len(region) - w + 1)):
                ks = region[a0:a0 + w]
                r = difflib.SequenceMatcher(a=l.words, b=[asr_words[k][0] for k in ks], autojunk=False).ratio()
                if r >= 0.7 and (best is None or r >= best[0] - 0.1):
                    best = (r, ks[0], ks[-1])   # later windows win ties (and near-ties)
        if best:
            l.start, l.end = asr_words[best[1]][1], asr_words[best[2]][2]
            hits[l.idx] = max(hits[l.idx], int(round(best[0] * n)))

    # interpolate the unmatched lines between the nearest matched neighbours
    total_end = asr_words[-1][2] if asr_words else 0.0
    for i, l in enumerate(dlg):
        if l.start is not None:
            continue
        prev_end = next((dlg[j].end for j in range(i - 1, -1, -1) if dlg[j].end is not None), 0.0)
        nxt = next((dlg[j] for j in range(i + 1, len(dlg)) if dlg[j].start is not None), None)
        next_start = nxt.start if nxt else total_end
        run = [l]
        j = i + 1
        while j < len(dlg) and dlg[j].start is None:
            run.append(dlg[j]); j += 1
        wsum = sum(max(1, len(r.words)) for r in run) or 1
        t = prev_end
        for r in run:
            dur = (next_start - prev_end) * max(1, len(r.words)) / wsum
            r.start, r.end = t, t + dur
            t += dur

    # monotonic sanity: never let a line start before the previous one ends
    for a, b in zip(dlg, dlg[1:]):
        if b.start < a.end:
            mid = (a.end + b.start) / 2
            a.end = b.start = mid

    align.last_hits = hits
    return make_report(lines, hits)


def make_report(lines, hits):
    report = []
    for l in dialogue(lines):
        n = len(l.words)
        h = hits.get(l.idx, 0)
        pct = 100.0 * h / n if n else 0
        report.append({'idx': l.idx, 'src_line': l.src_line, 'speaker': l.speaker,
                       'matched': f'{h}/{n}', 'pct': round(pct),
                       'start': round(l.start, 3), 'end': round(l.end, 3),
                       'flag': '' if pct >= 60 else ('MISSING' if h == 0 else 'WEAK'),
                       'text': l.text})
    return report


# ----------------------------------------------------------------------------- layer 2: silences

def speech_chunks(wav, noise_db=-35.0, min_sil=0.9):
    """Stretches of speech between silences, via ffmpeg silencedetect.
    Returns [(start, end), ...] in seconds. min_sil is the shortest gap that counts as a line change —
    set it just under the pause you leave between lines and just over the pauses inside them."""
    out = subprocess.run(['ffmpeg', '-hide_banner', '-nostats', '-i', wav, '-af',
                          f'silencedetect=noise={noise_db}dB:d={min_sil}', '-f', 'null', '-'],
                         capture_output=True, text=True).stderr
    starts = [float(x) for x in re.findall(r'silence_start:\s*([0-9.]+)', out)]
    ends = [float(x) for x in re.findall(r'silence_end:\s*([0-9.]+)', out)]
    dur = re.search(r'Duration:\s*(\d+):(\d+):([0-9.]+)', out)
    total = (int(dur.group(1)) * 3600 + int(dur.group(2)) * 60 + float(dur.group(3))) if dur else (ends[-1] if ends else 0.0)
    sil = sorted(zip(starts, ends + [total] * (len(starts) - len(ends))))
    chunks, t = [], 0.0
    for s, e in sil:
        if s - t > 0.05:
            chunks.append((t, s))
        t = e
    if total - t > 0.05:
        chunks.append((t, total))
    return chunks


def snap_to_chunks(lines, chunks, asr_words=None, hits=None, anchor_weight=1.0):
    """Assign every dialogue line, in order, to a contiguous run of speech chunks (≥1), covering all chunks,
    minimising  Σ |run_duration − expected_duration| / expected  +  anchor_weight · (ASR anchor outside run).
    Expected duration per line = words × (total speech time / total words). Boundaries between lines are
    then set to the middle of the silence between their chunk runs. Returns the number of lines snapped."""
    dlg = dialogue(lines)
    n, m = len(dlg), len(chunks)
    if n == 0 or m == 0:
        return 0
    if m < n:
        # fewer chunks than lines: the take didn't have enough pauses — fall back to splitting chunks evenly
        # by word count inside each chunk run; here we just assign lines proportionally and keep ASR times.
        return 0
    speech = sum(e - s for s, e in chunks)
    words = sum(max(1, len(l.words)) for l in dlg)
    spw = speech / words
    exp = [max(0.25, max(1, len(l.words)) * spw) for l in dlg]
    anchors = []
    for l in dlg:
        ok = l.start is not None and l.end is not None and (hits is None or hits.get(l.idx, 0) > 0)
        anchors.append(((l.start + l.end) / 2) if ok else None)
    # prefix sums of chunk durations for O(1) run duration
    INF = float('inf')
    # dp[i][k]: min cost assigning first i lines to first k chunks (k chunks consumed)
    dp = [[INF] * (m + 1) for _ in range(n + 1)]
    back = [[-1] * (m + 1) for _ in range(n + 1)]
    dp[0][0] = 0.0
    for i in range(1, n + 1):
        e_i = exp[i - 1]
        a_i = anchors[i - 1]
        for k in range(i, m - (n - i) + 1):          # leave at least one chunk per remaining line
            best, bj = INF, -1
            # run = chunks[j..k-1], j from i-1 .. k-1
            for j in range(i - 1, k):
                prev = dp[i - 1][j]
                if prev == INF:
                    continue
                rs, re_ = chunks[j][0], chunks[k - 1][1]
                dur = re_ - rs
                c = abs(dur - e_i) / e_i
                if a_i is not None and not (rs - 0.3 <= a_i <= re_ + 0.3):
                    c += anchor_weight * (1.0 + min(3.0, abs(a_i - (rs + re_) / 2) / max(1.0, e_i)))
                tot = prev + c
                if tot < best:
                    best, bj = tot, j
            dp[i][k], back[i][k] = best, bj
    if dp[n][m] == INF:
        return 0
    # walk back
    runs, k = [None] * n, m
    for i in range(n, 0, -1):
        j = back[i][k]
        runs[i - 1] = (j, k)
        k = j
    for i, l in enumerate(dlg):
        j, k = runs[i]
        l.start, l.end = chunks[j][0], chunks[k - 1][1]
    # boundaries: middle of the silence between consecutive runs
    for a, b in zip(dlg, dlg[1:]):
        if b.start > a.end:
            mid = (a.end + b.start) / 2
            a.end = b.start = mid
    return n


def boundaries(lines, total_len):
    """Cut points between consecutive dialogue lines: the middle of the silence between them, so breaths and
    room tone stay attached to a speaker. Tags (cuts, cards, sfx) inherit the boundary in front of the next
    dialogue line. Returns list of (line, seg_start, seg_end) for dialogue, and sets .start on tags."""
    dlg = dialogue(lines)
    segs = []
    for i, l in enumerate(dlg):
        s = 0.0 if i == 0 else (dlg[i - 1].end + l.start) / 2
        e = total_len if i == len(dlg) - 1 else (l.end + dlg[i + 1].start) / 2
        segs.append((l, s, e))
    seg_start = {l.idx: s for l, s, _ in segs}
    for i, l in enumerate(lines):
        if l.kind == 'dialogue':
            continue
        nxt = next((m for m in lines[i + 1:] if m.kind == 'dialogue'), None)
        l.start = seg_start[nxt.idx] if nxt else total_len
    return segs


def save_report(report, path):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(report, f, indent=1)
    bad = [r for r in report if r['flag']]
    print(f'aligned {len(report)} lines; {len(bad)} flagged', file=sys.stderr)
    for r in bad:
        print(f"  {r['flag']:8} src:{r['src_line']:4} {r['speaker']:8} {r['matched']:>6}  {r['text'][:60]}", file=sys.stderr)
