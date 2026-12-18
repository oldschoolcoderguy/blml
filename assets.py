#!/usr/bin/env python3
"""assets.py — the asset sheet. One spreadsheet that says, for everything an episode's script asks for, whether it exists.

    python assets.py episodes/ep01.blml                 -> build/ep01/assets.xlsx (+ a one-line summary per tab)
    python assets.py episodes/ep01.blml --import build/ep01/assets.xlsx
                                                        -> writes edited Prompt / Set / Refs / Notes cells back into
                                                           shots/shots.yaml and Note / Source / License back into
                                                           sfx/library.yaml, then regenerates the sheet

Tabs: Shots, SFX, Music, Refs, Text (cards and stamps; they render themselves and are listed so nothing is forgotten).

Colour = status, same meaning on every tab:
    GREEN   the file exists and it has a description (prompt / library entry / sentence)
    YELLOW  the file exists but the description is missing or still says TBD/TODO  — or the description exists but names
            something unknown (a ref tag that isn't in refs.yaml)
    RED     the file is missing
    GREY    in the library but not used by this script (parked shots, spare sfx)

The script is the source of truth for WHAT is needed; shots.yaml / sfx/library.yaml / refs.yaml are the source of truth for
HOW it's described; the folders are the source of truth for WHAT EXISTS. The sheet is a view of all three. Edit the files,
or edit the sheet and --import it; never maintain the sheet by hand as a fourth copy.
"""
import os, re, sys, argparse, glob
import yaml
from openpyxl import Workbook, load_workbook
from openpyxl.styles import PatternFill, Font, Alignment
from openpyxl.utils import get_column_letter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from rp import script as S
import shotcheck as SC

IMG_EXT = ['.png', '.jpg', '.jpeg', '.webp']
SND_EXT = ['.wav', '.mp3', '.m4a', '.flac', '.ogg']
FILL = {'green': 'C6EFCE', 'yellow': 'FFEB9C', 'red': 'FFC7CE', 'grey': 'E7E6E6'}
DICE_RE = re.compile(r'^(\d+)d(\d+)$', re.I)


def find_file(folder, name, exts):
    for e in exts:
        p = os.path.join(folder, name + e)
        if os.path.exists(p):
            return p
    return None


def load_yaml(path):
    return (yaml.safe_load(open(path, encoding='utf-8')) if os.path.exists(path) else None) or {}


def load_sfx_library():
    raw = load_yaml(os.path.join(HERE, 'sfx', 'library.yaml'))
    lib = dict(raw.get('sfx') or {})
    for k, v in raw.items():                       # entries someone added at top level still count
        if k != 'sfx' and isinstance(v, dict):
            lib[k] = v
    return lib


def tbd(x):
    return x is None or str(x).strip() == '' or str(x).strip().upper() in ('TBD', 'TODO', '?')


# ----------------------------------------------------------------------------------------------- gather
def gather(script_path, until=None):
    lines = S.parse(script_path)
    if until:
        lines = [ln for ln in lines if ln.src_line <= until]
    ep = os.path.splitext(os.path.basename(script_path))[0]
    shots_y = load_yaml(os.path.join(HERE, 'shots', 'shots.yaml'))
    shots_lib = shots_y.get('shots') or {}
    sets = shots_y.get('sets') or {}
    refs_lib = (load_yaml(os.path.join(HERE, 'refs', 'refs.yaml')) or {}).get('refs') or {}
    sfx_lib = load_sfx_library()
    alias = {}
    for k, v in sfx_lib.items():
        for a in (v or {}).get('aliases', []) or []:
            alias[str(a).lower()] = k

    # how long each cut holds: dialogue lines until the next cut/card, summed per shot name
    hold_idx, cur = {}, None
    uses, first, holds = {}, {}, {}
    for ln in lines:
        if ln.kind in ('cut', 'card'):
            cur = ln.idx
            hold_idx[cur] = 0
        elif ln.kind == 'dialogue' and cur is not None:
            hold_idx[cur] += 1

    rows = {'Shots': [], 'SFX': [], 'Music': [], 'Refs': [], 'Text': []}
    sc_refs = SC.load_refs()
    sref = SC.script_refs(script_path)

    # --- shots
    seen = []
    for ln in lines:
        if ln.kind != 'cut':
            continue
        name = ln.arg.strip()
        uses[name] = uses.get(name, 0) + 1
        first.setdefault(name, ln.src_line)
        holds[name] = holds.get(name, 0) + hold_idx.get(ln.idx, 0)
        if name not in seen:
            seen.append(name)
    for name in seen:
        ent = shots_lib.get(name) or {}
        if isinstance(ent, str):
            ent = {'prompt': ent}
        src = ent.get('reuse') or name
        f = find_file(os.path.join(HERE, 'shots'), src, IMG_EXT)
        prompt = (ent.get('prompt') or '').strip()
        full = (sets.get(ent.get('set') or '') or '') + ' ' + prompt
        refs = SC.refs_for(name, ent, full, sref.get(first[name], []), sc_refs)
        unknown = [t for t in refs if t not in refs_lib]
        problem = ''
        if not f:
            status, problem = 'red', 'no image in shots/'
        elif not prompt:
            status, problem = 'yellow', 'no prompt in shots.yaml'
        elif unknown:
            status, problem = 'yellow', 'unknown ref tag(s): ' + ', '.join(unknown)
        else:
            status = 'green'
        if name not in shots_lib:
            problem = (problem + '; ' if problem else '') + 'not in shots.yaml at all'
            status = 'red' if not f else 'yellow'
        rows['Shots'].append(dict(status=status, name=name, line=first[name], uses=uses[name], holds=holds[name],
                                  set=ent.get('set') or '', refs=', '.join(refs),
                                  file=os.path.relpath(f, HERE) if f else '', prompt=prompt,
                                  notes=ent.get('notes') or '', problem=problem))
    for name, ent in shots_lib.items():            # in the library, not in the script
        if name in seen:
            continue
        ent = ent if isinstance(ent, dict) else {'prompt': ent}
        f = find_file(os.path.join(HERE, 'shots'), ent.get('reuse') or name, IMG_EXT)
        rows['Shots'].append(dict(status='grey', name=name, line='', uses=0, holds='', set=ent.get('set') or '',
                                  refs=', '.join(SC.refs_for(name, ent, (sets.get(ent.get('set') or '') or '') + ' ' + (ent.get('prompt') or ''), [], sc_refs)), file=os.path.relpath(f, HERE) if f else '',
                                  prompt=(ent.get('prompt') or '').strip(), notes=ent.get('notes') or '',
                                  problem='parked' if ent.get('parked') else 'not used by this script'))

    # --- sfx
    sfx_uses, sfx_first = {}, {}
    for ln in lines:
        if ln.kind != 'sfx':
            continue
        n = ln.arg.strip().lower()
        m = DICE_RE.match(n)
        if m:
            n = 'd' + m.group(2)
        sfx_uses[n] = sfx_uses.get(n, 0) + 1
        sfx_first.setdefault(n, ln.src_line)
    for n in sfx_uses:
        key = n if n in sfx_lib else alias.get(n)
        ent = sfx_lib.get(key) or {}
        if isinstance(ent, str):
            ent = {'file': ent}
        f = None
        if ent.get('file'):
            p = os.path.join(HERE, 'sfx', ent['file'])
            f = p if os.path.exists(p) else find_file(os.path.join(HERE, 'sfx'), os.path.splitext(ent['file'])[0], SND_EXT)
        if not f:
            f = find_file(os.path.join(HERE, 'sfx'), n, SND_EXT)
        problem = ''
        if not f:
            status, problem = 'red', 'no sound file in sfx/'
        elif not key:
            status, problem = 'yellow', 'no entry in sfx/library.yaml (found by filename only)'
        elif tbd(ent.get('source')):
            status, problem = 'yellow', 'source/license TBD'
        else:
            status = 'green'
        rows['SFX'].append(dict(status=status, name=n, line=sfx_first[n], uses=sfx_uses[n],
                                file=os.path.relpath(f, HERE) if f else '', entry=key or '',
                                gain=ent.get('gain_db', ''), source=ent.get('source') or '', license=ent.get('license') or '',
                                note=ent.get('note') or '', problem=problem))
    for key, ent in sfx_lib.items():
        if key in sfx_uses or any(alias.get(u) == key for u in sfx_uses):
            continue
        ent = ent if isinstance(ent, dict) else {'file': ent}
        p = os.path.join(HERE, 'sfx', ent.get('file') or '')
        rows['SFX'].append(dict(status='grey', name=key, line='', uses=0, file=os.path.relpath(p, HERE) if os.path.exists(p) else '',
                                entry=key, gain=ent.get('gain_db', ''), source=ent.get('source') or '',
                                license=ent.get('license') or '', note=ent.get('note') or '', problem='not used by this script'))

    # --- music
    mus_uses, mus_first = {}, {}
    for ln in lines:
        if ln.kind == 'music' and ln.arg.strip().lower() != 'stop':
            n = ln.arg.strip()
            mus_uses[n] = mus_uses.get(n, 0) + 1
            mus_first.setdefault(n, ln.src_line)
    for n in mus_uses:
        f = find_file(os.path.join(HERE, 'music'), n, SND_EXT)
        rows['Music'].append(dict(status='green' if f else 'red', name=n, line=mus_first[n], uses=mus_uses[n],
                                  file=os.path.relpath(f, HERE) if f else '', problem='' if f else 'no file in music/'))
    for p in sorted(glob.glob(os.path.join(HERE, 'music', '*'))):
        n = os.path.splitext(os.path.basename(p))[0]
        if n not in mus_uses and os.path.splitext(p)[1].lower() in SND_EXT:
            rows['Music'].append(dict(status='grey', name=n, line='', uses=0, file=os.path.relpath(p, HERE), problem='not used by this script'))

    # --- refs
    used_by = {}
    for r in rows['Shots']:
        if r['status'] == 'grey':
            continue
        for t in [x.strip() for x in r['refs'].split(',') if x.strip()]:
            used_by.setdefault(t, []).append(r['name'])
    for tag, ent in refs_lib.items():
        ent = ent or {}
        fn = ent.get('file') or (tag + '.png')
        p = os.path.join(HERE, 'refs', fn)
        f = p if os.path.exists(p) else find_file(os.path.join(HERE, 'refs'), os.path.splitext(fn)[0], IMG_EXT)
        sentence = (ent.get('sentence') or '').strip()
        if not f:
            status, problem = 'red', 'no reference image in refs/'
        elif not sentence:
            status, problem = 'yellow', 'no sentence in refs.yaml'
        else:
            status, problem = 'green', ''
        if tag not in used_by:
            status, problem = 'grey', 'no shot in this script attaches it'
        rows['Refs'].append(dict(status=status, tag=tag, file=os.path.relpath(f, HERE) if f else '',
                                 used=len(used_by.get(tag, [])), shots=', '.join(used_by.get(tag, [])),
                                 match=', '.join(ent.get('match') or []), sentence=sentence, problem=problem))
    for tag in sorted(set(used_by) - set(refs_lib)):
        rows['Refs'].append(dict(status='red', tag=tag, file='', used=len(used_by[tag]), shots=', '.join(used_by[tag]),
                                 match='', sentence='', problem='tag not in refs.yaml'))

    # --- text (cards, stamps)
    for ln in lines:
        if ln.kind in ('card', 'stamp'):
            rows['Text'].append(dict(status='green', kind=ln.kind.upper(), line=ln.src_line, text=ln.arg.strip().strip('"'), problem=''))
    return ep, rows


# ----------------------------------------------------------------------------------------------- write
COLS = {
    'Shots': ['status', 'name', 'line', 'uses', 'holds', 'set', 'refs', 'file', 'prompt', 'notes', 'problem'],
    'SFX':   ['status', 'name', 'line', 'uses', 'file', 'entry', 'gain', 'source', 'license', 'note', 'problem'],
    'Music': ['status', 'name', 'line', 'uses', 'file', 'problem'],
    'Refs':  ['status', 'tag', 'file', 'used', 'shots', 'match', 'sentence', 'problem'],
    'Text':  ['status', 'kind', 'line', 'text', 'problem'],
}
WIDE = {'prompt': 90, 'sentence': 70, 'notes': 40, 'note': 40, 'problem': 40, 'text': 70, 'shots': 40, 'file': 34, 'refs': 28}
EDITABLE = {'Shots': ['set', 'refs', 'prompt', 'notes'], 'SFX': ['gain', 'source', 'license', 'note']}


def write_xlsx(ep, rows, out):
    wb = Workbook()
    wb.remove(wb.active)
    for tab, cols in COLS.items():
        ws = wb.create_sheet(tab)
        ws.append([c.upper() for c in cols])
        for c in ws[1]:
            c.font = Font(bold=True)
        for r in rows[tab]:
            ws.append([r.get(c, '') for c in cols])
            fill = PatternFill('solid', fgColor=FILL[r['status']])
            for c in ws[ws.max_row]:
                c.fill = fill
                c.alignment = Alignment(wrap_text=True, vertical='top')
        for i, c in enumerate(cols, 1):
            ws.column_dimensions[get_column_letter(i)].width = WIDE.get(c, 12 if c != 'name' and c != 'tag' else 22)
        if tab in EDITABLE:
            for i, c in enumerate(cols, 1):
                if c in EDITABLE[tab]:
                    ws.cell(row=1, column=i).font = Font(bold=True, color='1F5FBF')
        ws.freeze_panes = 'C2'
        ws.auto_filter.ref = ws.dimensions
    os.makedirs(os.path.dirname(out), exist_ok=True)
    wb.save(out)


def summary(rows):
    for tab, rs in rows.items():
        n = {k: sum(1 for r in rs if r['status'] == k) for k in FILL}
        print(f"{tab:6s} {len(rs):3d}   green {n['green']:3d}  yellow {n['yellow']:3d}  red {n['red']:3d}  grey {n['grey']:3d}")
        for r in rs:
            if r['status'] in ('red', 'yellow'):
                print(f"         {r['status']:6s} {r.get('name') or r.get('tag') or r.get('text')}: {r['problem']}")


# ----------------------------------------------------------------------------------------------- import
def import_xlsx(xlsx):
    """Blue-headed columns come back: Shots -> shots.yaml, SFX -> sfx/library.yaml. Header comments are kept; everything
    else is re-dumped, so inline comments in those two files become part of 'notes' or are dropped."""
    wb = load_workbook(xlsx)
    changed = 0
    # shots
    p = os.path.join(HERE, 'shots', 'shots.yaml')
    text = open(p, encoding='utf-8').read()
    head = ''.join(_leading_comments(text))
    y = yaml.safe_load(text) or {}
    shots = y.setdefault('shots', {})
    ws = wb['Shots']
    hdr = [str(c.value).lower() for c in ws[1]]
    for row in ws.iter_rows(min_row=2, values_only=True):
        d = dict(zip(hdr, row))
        name = (d.get('name') or '').strip()
        if not name:
            continue
        ent = shots.get(name)
        if ent is None:
            ent = shots[name] = {}
        if isinstance(ent, str):
            ent = shots[name] = {'prompt': ent}
        for col, key in (('prompt', 'prompt'), ('notes', 'notes'), ('set', 'set')):
            v = (d.get(col) or '').strip() if isinstance(d.get(col), str) else d.get(col)
            old = (ent.get(key) or '').strip() if isinstance(ent.get(key), str) else ent.get(key)
            if v and v != old:
                ent[key] = v; changed += 1
            elif not v and old:
                ent.pop(key); changed += 1
        refs = [t.strip() for t in str(d.get('refs') or '').split(',') if t.strip()]
        auto = SC.refs_for(name, {k: v for k, v in ent.items() if k != 'refs'},
                           (y.get('sets', {}).get(ent.get('set') or '') or '') + ' ' + (ent.get('prompt') or ''), [], SC.load_refs())
        existing = ent.get('refs') or []
        refs = [t for t in refs if t not in auto or t in existing]   # auto-matched tags stay implicit
        if refs != existing:
            if refs:
                ent['refs'] = refs
            else:
                ent.pop('refs', None)
            changed += 1
    if changed:
        open(p, 'w', encoding='utf-8').write(head + yaml.safe_dump(y, allow_unicode=True, sort_keys=False, width=110))
    shots_changed, changed = changed, 0
    # sfx
    p = os.path.join(HERE, 'sfx', 'library.yaml')
    text = open(p, encoding='utf-8').read()
    head = ''.join(_leading_comments(text))
    y = yaml.safe_load(text) or {}
    lib = y.setdefault('sfx', {})
    for k in [k for k in list(y) if k != 'sfx' and isinstance(y[k], dict)]:
        lib[k] = y.pop(k)                                  # fold stray top-level entries under sfx:
    ws = wb['SFX']
    hdr = [str(c.value).lower() for c in ws[1]]
    for row in ws.iter_rows(min_row=2, values_only=True):
        d = dict(zip(hdr, row))
        key = (d.get('entry') or d.get('name') or '').strip()
        if not key:
            continue
        ent = lib.get(key)
        if ent is None:
            ent = lib[key] = {'file': key + '.wav'}
        if isinstance(ent, str):
            ent = lib[key] = {'file': ent}
        for col in ('source', 'license', 'note'):
            v = d.get(col)
            v = v.strip() if isinstance(v, str) else v
            if v and v != ent.get(col):
                ent[col] = v; changed += 1
        g = d.get('gain')
        if g not in (None, '') and float(g) != float(ent.get('gain_db', 0) or 0):
            ent['gain_db'] = float(g); changed += 1
    if changed:
        open(p, 'w', encoding='utf-8').write(head + yaml.safe_dump(y, allow_unicode=True, sort_keys=False, width=110))
    print(f"imported {xlsx}: {shots_changed} shot field(s) and {changed} sfx field(s) changed; "
          f"{'' if shots_changed or changed else 'nothing rewritten'}")


def _leading_comments(text):
    out = []
    for l in text.splitlines(True):
        if l.startswith('#') or not l.strip():
            out.append(l)
        else:
            break
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('script')
    ap.add_argument('--import', dest='imp', metavar='XLSX', help='write edited cells back into shots.yaml / library.yaml first')
    ap.add_argument('--out', help='where to write the sheet (default build/<episode>/assets.xlsx)')
    ap.add_argument('--until', type=int, metavar='LINE', help='only count what the script asks for up to this source line '
                    '(e.g. the end of the cold open); library-only rows are then left out too')
    a = ap.parse_args()
    if a.imp:
        import_xlsx(a.imp)
    ep, rows = gather(a.script, a.until)
    build = os.path.expanduser(str((load_yaml(os.path.join(HERE, 'project.yaml')) or {}).get('build_dir', 'build')))
    if not os.path.isabs(build):
        build = os.path.join(HERE, build)
    out = a.out or os.path.join(build, ep.split('-to-line-')[0], ('assets.xlsx' if not a.until else f'assets-to-line-{a.until}.xlsx'))
    if a.until:
        rows = {k: [r for r in v if r['status'] != 'grey'] for k, v in rows.items()}
        ep = f"{ep}-to-line-{a.until}"
    write_xlsx(ep, rows, out)
    summary(rows)
    print('wrote', out)


if __name__ == '__main__':
    main()
