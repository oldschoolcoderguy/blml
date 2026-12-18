#!/usr/bin/env python3
"""A readable view of a BLML script: big type, one color per speaker, tags and comments dimmed.

    python blmlview.py episodes/ep01.blml                 -> build/<episode>/ep01-view.html (opens in any browser)
    python blmlview.py episodes/ep01.blml --size 24       -> bigger

It's for reading and marking up on a laptop or phone, not for editing: edit the .blml, re-run, refresh.
"""
import sys, os, re, html, argparse, hashlib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rp import project as P
HERE = os.path.dirname(os.path.abspath(__file__))
PALETTE = ['#E07A48', '#5FB4D1', '#8BC34A', '#D9B23A', '#C77DFF', '#FF7EB6', '#4DD0B5', '#F08C5A', '#9EC5FE', '#E6C07B']

def main():
    ap = argparse.ArgumentParser(); ap.add_argument('script'); ap.add_argument('--size', type=int, default=21)
    a = ap.parse_args()
    ep = os.path.splitext(os.path.basename(a.script))[0]
    out_dir = os.path.join(P.build_dir(HERE), ep); os.makedirs(out_dir, exist_ok=True)
    rows, speakers = [], {}
    for n, raw in enumerate(open(a.script, encoding='utf-8'), 1):
        s = raw.rstrip('\n')
        t = s.strip()
        if not t:
            rows.append(f'<div class="blank"></div>'); continue
        if t.startswith('#'):
            if re.match(r'^#\s*=+\s*$', t):
                rows.append('<hr>'); continue
            kind = 'scene' if re.match(r'^#\s*(SCENE|ACT|COLD OPEN)', t) else 'note'
            rows.append(f'<div class="{kind}"><span class="n">{n}</span>{html.escape(t)}</div>'); continue
        m = re.match(r'^\[(\w+)\s*(.*?)\]$', t)
        if m:
            rows.append(f'<div class="tag"><span class="n">{n}</span><b>{m.group(1)}</b> {html.escape(m.group(2))}</div>'); continue
        m = re.match(r'^([A-Z][A-Z0-9 \-]*?):\s*(.*)$', t)
        if m:
            spk, text = m.group(1), m.group(2)
            if spk not in speakers:
                speakers[spk] = PALETTE[len(speakers) % len(PALETTE)]
            rows.append(f'<div class="line" style="--c:{speakers[spk]}"><span class="n">{n}</span>'
                        f'<span class="spk">{html.escape(spk)}</span><span class="txt">{html.escape(text)}</span></div>'); continue
        rows.append(f'<div class="note"><span class="n">{n}</span>{html.escape(t)}</div>')
    legend = ''.join(f'<span style="--c:{c}"><i></i>{html.escape(s)}</span>' for s, c in speakers.items())
    page = f'''<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(ep)} — read view</title>
<style>
:root{{--size:{a.size}px}}
body{{margin:0;background:#15181C;color:#E6E3DA;font:var(--size)/1.5 "Segoe UI",system-ui,sans-serif;padding:24px max(16px,4vw) 80px}}
.legend{{display:flex;flex-wrap:wrap;gap:10px 22px;margin:0 0 28px;font-size:.8em;color:#9A9FA8}}
.legend span{{display:inline-flex;align-items:center;gap:8px}} .legend i{{width:14px;height:14px;border-radius:50%;background:var(--c);display:inline-block}}
.n{{display:inline-block;width:3.2em;color:#4F555E;font-size:.65em;font-family:Consolas,monospace;user-select:none;vertical-align:middle}}
.line{{margin:6px 0;padding:6px 10px 6px 0;border-left:4px solid var(--c);padding-left:12px}}
.spk{{color:var(--c);font-weight:700;letter-spacing:.04em;margin-right:14px;white-space:nowrap}}
.txt{{color:#F2EFE6}}
.tag{{color:#8FA3B8;font-family:Consolas,monospace;font-size:.78em;margin:4px 0 4px 16px}} .tag b{{color:#5FB4D1}}
.note{{color:#6F757E;font-size:.78em;margin:2px 0 2px 16px;font-style:italic}}
.scene{{color:#E07A48;font-family:Consolas,monospace;font-size:.78em;margin:26px 0 8px 16px;font-weight:600}}
.blank{{height:.6em}}
hr{{border:0;border-top:1px solid #2E333A;margin:22px 0 6px 16px}}
@media print{{body{{background:#fff;color:#111}} .txt{{color:#111}} .note{{color:#666}} .tag{{color:#555}}}}
</style></head><body>
<div class="legend">{legend}</div>
{chr(10).join(rows)}
</body></html>'''
    p = os.path.join(out_dir, f'{ep}-view.html')
    open(p, 'w', encoding='utf-8').write(page)
    print(f'{len(speakers)} speakers -> {p}')

if __name__ == '__main__':
    main()
