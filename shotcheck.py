#!/usr/bin/env python3
"""The image track's work order.

    python3 shotcheck.py episodes/ep01.blml [--prompts]

Lists every [CUT] in script order with: whether the image file exists, whether the shot has a prompt in
shots/shots.yaml, and how many lines it holds for. Writes build/<episode>/shotlist.md — every shot, in order,
with its full prompt (set + prompt + canon refs) and the dialogue that plays over it — so images can be generated
in parallel with recording, from the same script. --prompts also dumps build/<episode>/prompts.json for a batch
generator.

CANON REFS (the "this object again" problem). refs/refs.yaml is the registry: one tag per recurring thing, one
approved image, one sentence. A shot names its tags three ways, all additive:
    1. in the script, a comment right after the cut:      [CUT porch-01]
                                                           # refs: host, prop
    2. in shots/shots.yaml, on the shot:                    refs: [host, prop]
    3. automatically, when a tag's `match` words appear in the prompt text (so "chest" in a prompt pulls the chest).
    A shot can refuse a tag with  norefs: [tech]  — needed for the shot a reference is cropped FROM.
For each tag the work order appends the registry sentence to the prompt and lists the file to ATTACH. A tag whose
image is missing is flagged — that's a ref still to be approved.

[CARD] lines are listed too, as cards: they need no image (the pipeline renders them).
[STAMP] overlays are listed under the shot they sit on; they don't end the hold.
"""
import sys, os, json, re
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import yaml
from rp import script as S
from rp.mix import find_asset
from rp import project as P

HERE = os.path.dirname(os.path.abspath(__file__))
IMG_EXTS = ['.png', '.jpg', '.jpeg', '.webp']


def load_shots():
    p = os.path.join(HERE, 'shots', 'shots.yaml')
    if not os.path.exists(p):
        p = os.path.join(HERE, 'shots', 'library.yaml')
    if not os.path.exists(p):
        return {}, {}, ''
    d = yaml.safe_load(open(p, encoding='utf-8')) or {}
    return d.get('shots') or {}, d.get('sets') or {}, (d.get('style') or '').strip()


def load_refs():
    """refs/refs.yaml -> {tag: {file, sentence, match:[...]}} with file resolved to a path or None."""
    p = os.path.join(HERE, 'refs', 'refs.yaml')
    if not os.path.exists(p):
        return {}
    d = yaml.safe_load(open(p, encoding='utf-8')) or {}
    out = {}
    for tag, e in (d.get('refs') or {}).items():
        e = dict(e or {})
        f = e.get('file') or f'{tag}.png'
        path = os.path.join(HERE, 'refs', f)
        if not os.path.exists(path):
            path = find_asset(os.path.join(HERE, 'refs'), os.path.splitext(f)[0], IMG_EXTS)
        e['path'] = path
        e['match'] = [m.lower() for m in (e.get('match') or [])]
        out[tag] = e
    return out


def script_refs(path):
    """{cut src_line: [tags]} from '# refs: a, b' comment lines directly after a [CUT]."""
    out, cut_line = {}, None
    for n, raw in enumerate(S.read_text(path).splitlines(), 1):
        s = raw.strip()
        m = re.match(r'^\[CUT\s+(\S+)\]', s, re.I)
        if m:
            cut_line = n
            continue
        if cut_line is not None and s.startswith('#'):
            m = re.match(r'^#\s*refs?\s*:\s*(.+)$', s, re.I)
            if m:
                out.setdefault(cut_line, []).extend(t.strip() for t in re.split(r'[,\s]+', m.group(1)) if t.strip())
            continue
        if s:
            cut_line = None
    return out


def refs_for(name, entry, prompt_text, tags_from_script, refs):
    tags = []
    for t in list(tags_from_script) + list(entry.get('refs') or []):
        if t not in tags:
            tags.append(t)
    low = prompt_text.lower()
    block = set(entry.get('norefs') or [])      # e.g. the shot a ref is cropped FROM must not attach that ref
    for tag, e in refs.items():
        if tag not in tags and tag not in block and any(re.search(r'\b' + re.escape(w) + r'\b', low) for w in e['match']):
            tags.append(tag)
    return [t for t in tags if t not in block]


def full_prompt(entry, sets, style, ref_tags, refs):
    parts = []
    if style:
        parts.append(style)
    if entry.get('set') and sets.get(entry['set']):
        parts.append(sets[entry['set']].strip())
    if entry.get('prompt'):
        parts.append(entry['prompt'].strip())
    for t in ref_tags:
        s = (refs.get(t) or {}).get('sentence')
        if s:
            parts.append(s.strip().rstrip('.') + '.')
    return ' '.join(parts)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    want_json = '--prompts' in sys.argv
    shots, sets, style = load_shots()
    refs = load_refs()
    unknown_tags, missing_refs = set(), set()
    for path in args:
        lines = S.parse(path)
        sref = script_refs(path)
        ep = os.path.splitext(os.path.basename(path))[0]
        out_dir = os.path.join(P.build_dir(HERE), ep)
        os.makedirs(out_dir, exist_ok=True)

        # group: each cut/card holds the lines until the next cut/card
        holds = []
        cur = None
        for l in lines:
            if l.kind in ('cut', 'card'):
                cur = {'kind': l.kind, 'name': l.arg, 'src_line': l.src_line, 'lines': []}
                holds.append(cur)
            elif l.kind == 'stamp' and cur is not None:
                cur['lines'].append(f"[STAMP \"{l.arg}\"]")
            elif l.kind == 'dialogue' and cur is not None:
                cur['lines'].append(f"{l.speaker}: {l.text}")

        missing_file = missing_prompt = 0
        md = [f"# {ep} — shot list\n", f"{len({h['name'] for h in holds if h['kind']=='cut'})} distinct shots, "
              f"{len([h for h in holds if h['kind']=='card'])} cards. Generate the shots; the cards render themselves.\n"]
        if refs:
            md.append("Canon refs live in `refs/` (see refs/refs.yaml). Each shot lists what to ATTACH; the prompt already "
                      "includes the matching sentence.\n")
        prompts = []
        seen = set()
        print(f"== {path}")
        # a card or cut with nothing under it and no [PAUSE] shows for zero seconds
        pause_after = set()
        prev = None
        for l in lines:
            if l.kind == 'pause' and prev is not None:
                pause_after.add(prev)
            elif l.kind in ('cut', 'card'):
                prev = l.src_line
        for i, h in enumerate(holds, 1):
            if not h['lines'] and h['src_line'] not in pause_after:
                print(f"     WARNING: line {h['src_line']} [{h['kind'].upper()} {h['name']}] has no dialogue and no [PAUSE] after it — it will show for 0 s")
            if h['kind'] == 'card':
                print(f"{i:3d}  card     [CARD \"{h['name']}\"]  ({len(h['lines'])} lines)")
                md.append(f"\n## {i}. CARD — “{h['name']}”\n")
                if h['lines']:
                    md.append("Plays over:\n\n> " + "\n> ".join(h['lines']) + "\n")
                continue
            name = h['name']
            entry = shots.get(name) or {}
            target = entry.get('reuse') or name
            f = entry.get('file')
            img = os.path.join(HERE, 'shots', f) if f and os.path.exists(os.path.join(HERE, 'shots', f)) \
                else find_asset(os.path.join(HERE, 'shots'), target, IMG_EXTS)
            has_prompt = bool(entry.get('prompt')) or bool(entry.get('reuse'))
            st = ('ok      ' if img else 'NO IMAGE') + ('  ' if has_prompt else '  NO PROMPT')
            dup = '  (reused)' if name in seen else ''
            if not img and name not in seen:
                missing_file += 1
            if not has_prompt and name not in seen:
                missing_prompt += 1
            seen.add(name)
            tags = refs_for(name, entry, entry.get('prompt') or '', sref.get(h['src_line'], []), refs)
            for t in tags:
                if t not in refs:
                    unknown_tags.add(t)
                elif not refs[t]['path']:
                    missing_refs.add(t)
            tag_note = ('  refs: ' + ','.join(tags)) if tags else ''
            print(f"{i:3d}  {st}  [CUT {name}]  holds {len(h['lines'])} lines  (line {h['src_line']}){dup}{tag_note}")
            md.append(f"\n## {i}. `{name}`" + (f"  ← same file as `{entry['reuse']}`" if entry.get('reuse') else '') + "\n")
            if entry.get('reuse'):
                md.append(f"Reuses **{entry['reuse']}**; no new image.\n")
            elif has_prompt:
                fp = full_prompt(entry, sets, style, tags, refs)
                md.append(f"**Prompt:** {fp}\n")
                if tags:
                    att = []
                    for t in tags:
                        e = refs.get(t)
                        if e is None:
                            att.append(f"`{t}` — UNKNOWN TAG (add it to refs/refs.yaml)")
                        elif e['path']:
                            att.append(f"`{t}` → {os.path.relpath(e['path'], HERE)}")
                        else:
                            att.append(f"`{t}` — NO REF IMAGE YET (approve one into refs/)")
                    md.append("**Attach:** " + "; ".join(att) + "\n")
                if name not in [p['name'] for p in prompts]:
                    prompts.append({'name': name, 'file': f"shots/{name}.png", 'prompt': fp,
                                    'set': entry.get('set'), 'notes': entry.get('notes'),
                                    'refs': [{'tag': t, 'file': (refs.get(t) or {}).get('path'),
                                              'sentence': (refs.get(t) or {}).get('sentence')} for t in tags]})
            else:
                md.append("**Prompt:** _(none yet — add it to shots/shots.yaml)_\n")
            if entry.get('notes'):
                md.append(f"_Notes: {entry['notes']}_\n")
            md.append(("Plays over:\n\n> " + "\n> ".join(h['lines']) + "\n") if h['lines'] else "_(no dialogue; a beat)_\n")

        open(os.path.join(out_dir, 'shotlist.md'), 'w', encoding='utf-8').write("\n".join(md))
        if want_json:
            json.dump(prompts, open(os.path.join(out_dir, 'prompts.json'), 'w', encoding='utf-8'), indent=2)
        n_shots = len({h['name'] for h in holds if h['kind'] == 'cut'})
        print(f"\n{n_shots} distinct shots: {missing_file} without an image, {missing_prompt} without a prompt.",
              file=sys.stderr)
        if unknown_tags:
            print(f"unknown ref tags (add to refs/refs.yaml): {', '.join(sorted(unknown_tags))}", file=sys.stderr)
        if missing_refs:
            print(f"ref tags with no approved image yet (put one in refs/): {', '.join(sorted(missing_refs))}", file=sys.stderr)
        print(f"wrote {os.path.relpath(os.path.join(out_dir, 'shotlist.md'), HERE)}"
              + (f" and prompts.json" if want_json else ''), file=sys.stderr)


if __name__ == '__main__':
    main()
