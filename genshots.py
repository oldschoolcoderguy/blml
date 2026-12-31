#!/usr/bin/env python3
r"""genshots.py — generate shot candidates from the script, no clicking.

    python genshots.py episodes\ep01.blml --until 76                 # every missing cold-open shot, 2 candidates each
    python genshots.py episodes\ep01.blml --shot mars-sector7-01 -n 3
    python genshots.py episodes\ep01.blml --until 76 --dry-run        # show the plan: prompts, refs, what's blocked
    python genshots.py episodes\ep01.blml --approve mars-sector7-01 2  # candidate 2 -> shots\mars-sector7-01.png
    python genshots.py episodes\ep01.blml --sheet                     # (re)write candidates\shots\contact-sheet.html

Backends (--backend, default from project.yaml images: backend, else codex):
    codex   runs `codex exec` with the $imagegen skill and the reference images attached. Uses your ChatGPT plan's
            limits, no API key. Needs the Codex CLI installed and signed in (`codex login`). Generated files land in
            ~/.codex/generated_images; this script moves the new ones into candidates\shots\.
    api     calls the OpenAI Images API directly (OPENAI_API_KEY in the environment, never in a file). Metered.
            With reference images it uses the edits endpoint (refs attached), otherwise generations.

Plan and discipline, both backends:
  * the prompt is the one shotcheck builds (style line + set + shot prompt + ref sentences), plus the negative list;
  * a shot whose ATTACH list names an image that doesn't exist yet is BLOCKED (make the establishing shot first);
  * approved shots (shots\<name>.png exists) are skipped unless --force;
  * every candidate is candidates\shots\<name>-NN.png, never shots\; approving is --approve, or moving the file yourself.
"""
import os, sys, json, time, glob, shutil, argparse, subprocess, base64, html
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import yaml
import shotcheck as SC
from rp import script as S

HERE = os.path.dirname(os.path.abspath(__file__))
IMG_EXT = ['.png', '.jpg', '.jpeg', '.webp']
NEG = ("Negative: no text except the canonical text named in the prompt; no captions, titles, overlays or watermark; "
       "no comic exaggeration; no masks on Martians; no second light source; no photorealistic rendering.")


def cfg_images():
    try:
        return (yaml.safe_load(open(os.path.join(HERE, 'project.yaml'), encoding='utf-8')) or {}).get('images') or {}
    except FileNotFoundError:
        return {}


def find(folder, name):
    for e in IMG_EXT:
        p = os.path.join(folder, name + e)
        if os.path.exists(p):
            return p
    return None


def plan(script, until=0, only=None, force=False):
    """[{name, prompt, refs:[(tag, path|None)], blocked:[why], approved:bool}] in script order, deduplicated."""
    lines = S.parse(script)
    lib, sets, style = SC.load_shots()
    refs = SC.load_refs()
    sref = SC.script_refs(script)
    out, seen = [], set()
    for l in lines:
        if l.kind != 'cut' or (until and l.src_line > until):
            continue
        name = l.arg.strip()
        if name in seen or (only and name not in only):
            continue
        seen.add(name)
        ent = lib.get(name) or {}
        ent = ent if isinstance(ent, dict) else {'prompt': ent}
        full = (sets.get(ent.get('set') or '') or '') + ' ' + (ent.get('prompt') or '')
        tags = SC.refs_for(name, ent, full, sref.get(l.src_line, []), refs)
        prompt = SC.full_prompt(ent, sets, style, tags, refs) + ' ' + NEG
        att, blocked = [], []
        for t in tags:
            p = (refs.get(t) or {}).get('path')
            att.append((t, p))
            if not p:
                blocked.append(f'ref {t!r} has no image in refs/ yet')
        # a derived shot attaches its establishing shot: shots.yaml `attach: [other-shot]`
        for other in ent.get('attach') or []:
            p = find(os.path.join(HERE, 'shots'), other)
            att.append((other, p))
            if not p:
                blocked.append(f'needs approved shots/{other}.png first')
        if not (ent.get('prompt') or '').strip():
            blocked.append('no prompt in shots.yaml')
        approved = bool(find(os.path.join(HERE, 'shots'), ent.get('reuse') or name))
        if approved and not force:
            blocked.append('already approved (use --force to make more candidates)')
        out.append(dict(name=name, prompt=prompt, refs=att, blocked=blocked, approved=approved, src_line=l.src_line,
                        notes=ent.get('notes') or ''))
    return out


def next_index(cdir, name):
    n = 0
    for p in glob.glob(os.path.join(cdir, f'{name}-*.png')):
        try:
            n = max(n, int(os.path.splitext(p)[0].rsplit('-', 1)[1]))
        except ValueError:
            pass
    return n + 1


# ------------------------------------------------------------------------------------------------ backends
def _snapshot(dirs):
    out = set()
    for d in dirs:
        if os.path.isdir(d):
            for root, _, files in os.walk(d):
                for f in files:
                    if os.path.splitext(f)[1].lower() in IMG_EXT:
                        out.add(os.path.join(root, f))
                if root.count(os.sep) - d.count(os.sep) >= 2:
                    break
    return out


def gen_codex(item, out_path, size, model=None):
    exe = shutil.which('codex') or shutil.which('codex.cmd') or shutil.which('codex.exe')
    if not exe:
        raise RuntimeError('Codex CLI not found. Install Node (winget install OpenJS.NodeJS.LTS), open a new window, '
                           'npm install -g @openai/codex, codex login  —  or use --backend api with OPENAI_API_KEY set')
    codex_home = os.path.expanduser(os.environ.get('CODEX_HOME', '~/.codex'))
    watch = [os.path.join(codex_home, 'generated_images'), codex_home, HERE, os.getcwd(), os.path.dirname(out_path)]
    before = _snapshot(watch)
    t0 = time.time()
    refs = [p for _, p in item['refs'] if p]
    instr = ("$imagegen Generate exactly ONE image, aspect 16:9 (size " + size + "), using the prompt below VERBATIM — "
             "do not paraphrase, shorten, add or remove anything. The attached images are references for the recurring "
             "people, objects and places the prompt mentions; match them. Save the image as " + out_path.replace('\\', '/') +
             " . Do nothing else, edit no other files, and reply with the saved image path only.\n\nPROMPT:\n" + item['prompt'])
    cdir = os.path.dirname(out_path)
    # flag sets, most capable first; an older CLI that rejects a flag ("unexpected argument") gets the next set
    skip = ['--skip-git-repo-check']            # the radioplay folder is not a git repo, and need not be
    attempts = [skip + ['--sandbox', 'workspace-write', '--add-dir', cdir, '-C', HERE],
                skip + ['--sandbox', 'workspace-write', '-C', HERE],
                skip + ['-C', HERE],
                ['-C', HERE],
                []]
    log = os.path.join(cdir, 'codex-last.log')
    r = None
    for flags in attempts:
        cmd = [exe, 'exec'] + flags
        if model:
            cmd += ['-m', model]
        if refs:
            cmd += ['-i', ','.join(refs)]
        # the prompt goes in on stdin: a .cmd wrapper on Windows mangles a long quoted argument
        r = subprocess.run(cmd, input=instr, capture_output=True, text=True, timeout=900, encoding='utf-8', errors='replace')
        with open(log, 'a' if flags is not attempts[0] else 'w', encoding='utf-8') as f:
            f.write('CMD: ' + ' '.join(cmd) + '  < prompt on stdin\n\n--- stdout ---\n' + (r.stdout or '') +
                    '\n--- stderr ---\n' + (r.stderr or '') + '\n\n')
        if r.returncode == 0 or 'unexpected argument' not in (r.stderr or ''):
            break
    if os.path.exists(out_path) and os.path.getmtime(out_path) >= t0 - 1:
        return                                   # it did what it was told
    new = [p for p in _snapshot(watch) - before if os.path.getmtime(p) >= t0 - 1]
    if not new:
        raise RuntimeError(f'codex produced no image (exit {r.returncode}); its output is in {log}')
    new.sort(key=os.path.getmtime)
    shutil.move(new[-1], out_path)
    for i, extra in enumerate(new[:-1], 1):      # it was told one; if it made more, keep them
        shutil.move(extra, out_path.replace('.png', f'-extra{i}.png'))


def gen_api(item, out_path, size, model=None):
    import requests
    key = os.environ.get('OPENAI_API_KEY')
    if not key:
        raise RuntimeError('OPENAI_API_KEY is not set')
    model = model or 'gpt-image-1.5'
    refs = [p for _, p in item['refs'] if p]
    hdr = {'Authorization': f'Bearer {key}'}
    if refs:
        files = [('image[]', (os.path.basename(p), open(p, 'rb'), 'image/png')) for p in refs]
        r = requests.post('https://api.openai.com/v1/images/edits', headers=hdr, files=files,
                          data={'model': model, 'prompt': item['prompt'], 'size': size, 'n': 1, 'quality': 'high'}, timeout=600)
    else:
        r = requests.post('https://api.openai.com/v1/images/generations', headers=hdr,
                          json={'model': model, 'prompt': item['prompt'], 'size': size, 'n': 1, 'quality': 'high'}, timeout=600)
    if r.status_code != 200:
        raise RuntimeError(f'OpenAI {r.status_code}: {r.text[:400]}')
    b64 = r.json()['data'][0]['b64_json']
    open(out_path, 'wb').write(base64.b64decode(b64))


BACKENDS = {'codex': gen_codex, 'api': gen_api}


# ------------------------------------------------------------------------------------------------ contact sheet
def write_sheet(cdir, items_by_name=None):
    cands = sorted(glob.glob(os.path.join(cdir, '*-[0-9][0-9]*.png')))
    groups = {}
    for p in cands:
        name = os.path.basename(p).rsplit('-', 1)[0]
        groups.setdefault(name, []).append(p)
    parts = ['<!doctype html><meta charset="utf-8"><title>candidates</title>',
             '<style>body{background:#0f1620;color:#e7e2d6;font:15px Georgia,serif;margin:24px}h2{color:#e2673c;margin:34px 0 8px}'
             '.row{display:flex;flex-wrap:wrap;gap:12px}figure{margin:0;width:460px}img{width:460px;border:1px solid #26313f}'
             'figcaption{font:12px ui-monospace,monospace;color:#b9b4a8;margin-top:4px}.ok{color:#3fc1b8}p.p{color:#7e8896;font-size:13px;max-width:1400px}</style>',
             f'<h1>candidates — {time.strftime("%Y-%m-%d %H:%M")}</h1>',
             '<p class="p">Approve one: <code>python genshots.py episodes\\ep01.blml --approve &lt;shot&gt; &lt;NN&gt;</code> — or move the file to shots\\&lt;shot&gt;.png yourself.</p>']
    for name, ps in groups.items():
        appr = find(os.path.join(HERE, 'shots'), name)
        parts.append(f'<h2>{html.escape(name)}' + (' <span class="ok">approved</span>' if appr else '') + '</h2>')
        if items_by_name and name in items_by_name:
            parts.append(f'<p class="p">{html.escape(items_by_name[name]["prompt"][:700])}…</p>')
        parts.append('<div class="row">')
        if appr:
            parts.append(f'<figure><img src="../../shots/{os.path.basename(appr)}"><figcaption class="ok">shots/{os.path.basename(appr)} (approved)</figcaption></figure>')
        for p in ps:
            parts.append(f'<figure><img src="{os.path.basename(p)}"><figcaption>{os.path.basename(p)}</figcaption></figure>')
        parts.append('</div>')
    out = os.path.join(cdir, 'contact-sheet.html')
    open(out, 'w', encoding='utf-8').write('\n'.join(parts))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('script')
    ap.add_argument('--until', type=int, default=0)
    ap.add_argument('--shot', action='append', help='only this shot (repeatable)')
    ap.add_argument('-n', type=int, default=2, help='candidates per shot')
    ap.add_argument('--backend', choices=list(BACKENDS), default=None)
    ap.add_argument('--model', default=None, help='api: gpt-image-1.5 (default) / codex: passed as -m')
    ap.add_argument('--size', default=None, help='default 1536x1024 (16:9-ish, 3:2); try 1920x1080 on api if accepted')
    ap.add_argument('--force', action='store_true', help='make candidates for shots that already have an approved image')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--approve', nargs=2, metavar=('SHOT', 'NN'))
    ap.add_argument('--sheet', action='store_true', help='only rewrite the contact sheet')
    a = ap.parse_args()
    ic = cfg_images()
    backend = a.backend or ic.get('backend') or 'codex'
    size = a.size or ic.get('size') or '1536x1024'
    cdir = os.path.join(HERE, '..', 'candidates', 'shots') if os.path.isdir(os.path.join(HERE, '..', 'candidates')) else os.path.join(HERE, 'candidates', 'shots')
    cdir = os.path.abspath(ic.get('candidates') or cdir)
    os.makedirs(cdir, exist_ok=True)

    if a.approve:
        import tidy
        tidy.approve('shots', a.approve[0], a.approve[1])
        write_sheet(cdir)
        return

    items = plan(a.script, a.until, set(a.shot) if a.shot else None, a.force)
    if a.sheet:
        print('sheet ->', write_sheet(cdir, {i['name']: i for i in items})); return

    todo = [i for i in items if not i['blocked']]
    for i in items:
        flag = 'OK     ' if not i['blocked'] else ('done   ' if i['approved'] and len(i['blocked']) == 1 else 'BLOCKED')
        print(f"{flag} {i['name']:24s} refs: {', '.join(t for t, _ in i['refs']) or '-'}")
        for b in i['blocked']:
            print(f'           {b}')
    if a.dry_run:
        for i in todo:
            print(f"\n== {i['name']}\n{i['prompt']}\n")
        print(f'{len(todo)} shot(s) would be generated x {a.n} via {backend} at {size}')
        return
    if not todo:
        print('nothing to do'); return

    gen = BACKENDS[backend]
    made = 0
    for i in todo:
        for k in range(a.n):
            idx = next_index(cdir, i['name'])
            out = os.path.join(cdir, f"{i['name']}-{idx:02d}.png")
            t0 = time.time()
            try:
                gen(i, out, size, a.model)
                made += 1
                print(f"  {i['name']}-{idx:02d}.png  ({time.time()-t0:.0f}s)")
            except Exception as e:
                print(f"  FAILED {i['name']} #{idx}: {e}", file=sys.stderr)
                break
    print(f'{made} candidate(s) -> {cdir}')
    print('sheet ->', write_sheet(cdir, {i['name']: i for i in items}))


if __name__ == '__main__':
    main()
