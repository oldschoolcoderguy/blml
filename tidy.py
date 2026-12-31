#!/usr/bin/env python3
r"""tidy.py — keep the asset folders honest.  A bare name is approved; a suffix is a draft; nothing else lives in shots/.

    python tidy.py                     # report: what is where, what would move (changes nothing)
    python tidy.py --apply             # do the moves
    python tidy.py --approve shots mars-reverse-01 2      # candidates\shots\mars-reverse-01-02.png -> shots\mars-reverse-01.png
    python tidy.py --approve refs tech 1                  # same for refs/, sfx/, music/
    python tidy.py --retire shots jpl-monitor-01          # an approved file you no longer want -> _retired/, dated

THE CONVENTION
    shots\<name>.png         approved canon; the only thing the pipeline reads.  Same for refs\, sfx\, music\.
    candidates\<kind>\<name>-NN.png            a draft waiting for approval (NN = 01, 02 ...; -v1, -extra1 etc also count)
    candidates\<kind>\_retired\<name>-YYYYMMDD[-HHMM].png   a former approved file, or drafts for a shot that is now approved
    Anything in shots\ (refs\, sfx\, music\) that is not a bare asset name is a draft in the wrong place: tidy moves it.
    Drafts for a shot that already has an approved file are retired, unless --keep-drafts.

Explorer rule of thumb: if you can see a dash-number in the name, it is not canon.  If it is in _retired, it is history.
"""
import os, re, sys, glob, shutil, time, argparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                                   # the show folder (BrentLowell)
CAND = os.path.join(ROOT, 'candidates')
KINDS = {'shots': ['.png', '.jpg', '.jpeg', '.webp'],
         'refs':  ['.png', '.jpg', '.jpeg', '.webp'],
         'sfx':   ['.wav', '.mp3', '.m4a', '.flac', '.ogg'],
         'music': ['.wav', '.mp3', '.m4a', '.flac', '.ogg']}


def classify(base, names):
    """'approved' if base is a known name; ('draft', name, tag) if base = known name + '-' + something; else None."""
    if base in names:
        return 'approved', base, ''
    for n in sorted(names, key=len, reverse=True):
        if base.startswith(n + '-'):
            return 'draft', n, base[len(n) + 1:]
    return None, base, ''
KEEP_IN_PLACE = {'shots': ['.yaml', '.md', '.txt'], 'refs': ['.yaml', '.md', '.txt'], 'sfx': ['.yaml', '.md', '.txt'], 'music': ['.md', '.txt']}


def stamp():
    return time.strftime('%Y%m%d-%H%M')


def retire_path(kind, base, ext):
    d = os.path.join(CAND, kind, '_retired')
    p = os.path.join(d, f'{base}-{stamp()}{ext}')
    n = 1
    while os.path.exists(p):
        p = os.path.join(d, f'{base}-{stamp()}-{n}{ext}'); n += 1
    return p


def known_names(kind):
    """Names the show actually refers to, so a bare file nobody uses can be flagged."""
    names = set()
    try:
        import yaml
        if kind == 'shots':
            d = yaml.safe_load(open(os.path.join(HERE, 'shots', 'shots.yaml'), encoding='utf-8')) or {}
            names |= set((d.get('shots') or {}).keys())
        elif kind == 'refs':
            d = yaml.safe_load(open(os.path.join(HERE, 'refs', 'refs.yaml'), encoding='utf-8')) or {}
            for tag, e in (d.get('refs') or {}).items():
                names.add(tag); names.add(os.path.splitext((e or {}).get('file') or tag)[0])
        elif kind == 'sfx':
            d = yaml.safe_load(open(os.path.join(HERE, 'sfx', 'library.yaml'), encoding='utf-8')) or {}
            for k, e in (d.get('sfx') or d).items():
                if isinstance(e, dict):
                    names.add(k); names.add(os.path.splitext(os.path.basename(e.get('file') or k))[0])
    except Exception:
        pass
    # anything a script names
    from rp import script as S
    for ep in glob.glob(os.path.join(HERE, 'episodes', '*.blml')):
        try:
            for l in S.parse(ep):
                if kind == 'shots' and l.kind == 'cut':
                    names.add(l.arg.strip())
                elif kind == 'sfx' and l.kind == 'sfx':
                    names.add(l.arg.strip().lower())
                elif kind == 'music' and l.kind == 'music' and l.arg.strip().lower() != 'stop':
                    names.add(l.arg.strip())
        except Exception:
            pass
    return names


def plan():
    """List of (action, src, dst, why).  action: move | retire | note."""
    acts = []
    # 1. a second candidates folder inside radioplay (the image thread saved there) -> the real one
    inner = os.path.join(HERE, 'candidates')
    if os.path.isdir(inner):
        for root, _, files in os.walk(inner):
            for f in files:
                rel = os.path.relpath(os.path.join(root, f), inner)
                acts.append(('move', os.path.join(root, f), os.path.join(CAND, rel), 'candidates belong beside radioplay, not inside it'))
    for kind, exts in KINDS.items():
        folder = os.path.join(HERE, kind)
        if not os.path.isdir(folder):
            continue
        names = known_names(kind)
        approved = {}
        # 2. the approved folder: bare names stay, drafts leave, unknown bare names are flagged
        for f in sorted(os.listdir(folder)):
            p = os.path.join(folder, f)
            if not os.path.isfile(p):
                continue
            base, ext = os.path.splitext(f)
            if ext.lower() not in exts:
                if ext.lower() not in KEEP_IN_PLACE.get(kind, []):
                    acts.append(('note', p, '', 'not an asset for this folder; left alone'))
                continue
            what, name, tag = classify(base, names)
            if what == 'draft':
                acts.append(('move', p, os.path.join(CAND, kind, f), f'draft "-{tag}" of {name} has no place in {kind}\\'))
                continue
            approved[base] = p
            if what is None and kind != 'music':
                acts.append(('note', p, '', f'nothing refers to this name (not in any script or the {kind} registry): canon, orphan, or misnamed?'))
        # 3. the candidates folder: drafts for approved names get retired
        cdir = os.path.join(CAND, kind)
        if os.path.isdir(cdir):
            for f in sorted(os.listdir(cdir)):
                p = os.path.join(cdir, f)
                base, ext = os.path.splitext(f)
                if not os.path.isfile(p) or ext.lower() not in exts:
                    continue
                what, name, tag = classify(base, names)
                if what == 'approved':
                    acts.append(('note', p, '', f'a bare approved name sitting in candidates: --approve it (rename to {base}-01 first) or delete it'))
                    continue
                if what is None:
                    acts.append(('note', p, '', 'no shot by this name in any script or registry; keep for reference or delete'))
                    continue
                if name in approved:
                    acts.append(('retire', p, retire_path(kind, base, ext), f'{name} is approved; this draft is history'))
    return acts


def do(acts, apply):
    for a, src, dst, why in acts:
        rel = os.path.relpath(src, ROOT)
        if a == 'note':
            print(f'  note    {rel}: {why}')
        else:
            print(f'  {a:7s} {rel} -> {os.path.relpath(dst, ROOT)}   ({why})')
            if apply:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                if os.path.exists(dst):
                    b, e = os.path.splitext(dst); dst = f'{b}-{stamp()}{e}'
                shutil.move(src, dst)
    if apply:
        inner = os.path.join(HERE, 'candidates')
        if os.path.isdir(inner) and not any(files for _, _, files in os.walk(inner)):
            shutil.rmtree(inner, ignore_errors=True)


def approve(kind, name, nn, keep_drafts=False):
    exts = KINDS[kind]
    cdir = os.path.join(CAND, kind)
    src = None
    for tag in (f'{int(nn):02d}', str(nn), f'v{nn}'):
        for e in exts:
            p = os.path.join(cdir, f'{name}-{tag}{e}')
            if os.path.exists(p):
                src = p; break
        if src:
            break
    if not src:
        sys.exit(f'no draft {name}-{nn} in {os.path.relpath(cdir, ROOT)}')
    ext = os.path.splitext(src)[1]
    dst = os.path.join(HERE, kind, name + ext)
    for e in exts:                                       # retire whatever is approved now, any extension
        old = os.path.join(HERE, kind, name + e)
        if os.path.exists(old):
            r = retire_path(kind, name, e); os.makedirs(os.path.dirname(r), exist_ok=True); shutil.move(old, r)
            print(f'  retired {os.path.relpath(old, ROOT)} -> {os.path.relpath(r, ROOT)}')
    shutil.copy2(src, dst)
    print(f'  approved {os.path.relpath(src, ROOT)} -> {os.path.relpath(dst, ROOT)}')
    if not keep_drafts:
        for p in glob.glob(os.path.join(cdir, f'{name}-*')):
            if os.path.isfile(p) and os.path.splitext(p)[1].lower() in exts:
                r = retire_path(kind, os.path.splitext(os.path.basename(p))[0], os.path.splitext(p)[1])
                os.makedirs(os.path.dirname(r), exist_ok=True); shutil.move(p, r)
        print(f'  other {name} drafts -> candidates\\{kind}\\_retired\\')


def retire(kind, name):
    for e in KINDS[kind]:
        p = os.path.join(HERE, kind, name + e)
        if os.path.exists(p):
            r = retire_path(kind, name, e); os.makedirs(os.path.dirname(r), exist_ok=True); shutil.move(p, r)
            print(f'  retired {os.path.relpath(p, ROOT)} -> {os.path.relpath(r, ROOT)}'); return
    sys.exit(f'no approved {kind}\\{name}')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--apply', action='store_true', help='make the moves (default: report only)')
    ap.add_argument('--keep-drafts', action='store_true', help='do not retire drafts of approved names')
    ap.add_argument('--approve', nargs=3, metavar=('KIND', 'NAME', 'NN'))
    ap.add_argument('--retire', nargs=2, metavar=('KIND', 'NAME'))
    ap.add_argument('--park', action='store_true', help='move candidates whose names match nothing (pre-naming files) to _retired\\pre-naming\\')
    a = ap.parse_args()
    if a.approve:
        approve(a.approve[0], a.approve[1], a.approve[2], a.keep_drafts); return
    if a.retire:
        retire(*a.retire); return
    if a.park:
        n = 0
        for kind, exts in KINDS.items():
            cdir = os.path.join(CAND, kind)
            if not os.path.isdir(cdir):
                continue
            names = known_names(kind)
            for f in sorted(os.listdir(cdir)):
                p = os.path.join(cdir, f); base, ext = os.path.splitext(f)
                if os.path.isfile(p) and ext.lower() in exts and classify(base, names)[0] is None:
                    d = os.path.join(cdir, '_retired', 'pre-naming'); os.makedirs(d, exist_ok=True)
                    shutil.move(p, os.path.join(d, f)); print(f'  parked candidates\\{kind}\\{f}'); n += 1
        print(f'{n} file(s) parked in _retired\\pre-naming'); return
    acts = plan()
    if a.keep_drafts:
        acts = [x for x in acts if x[0] != 'retire']
    if not acts:
        print('tidy: folders are clean'); return
    do(acts, a.apply)
    moves = sum(1 for x in acts if x[0] != 'note')
    print(f'{moves} move(s) {"done" if a.apply else "planned — run with --apply"}')


if __name__ == '__main__':
    main()
