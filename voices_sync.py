#!/usr/bin/env python3
"""Fill eleven_voice IDs in voices.yaml from your ElevenLabs account, by name.

Naming convention in ElevenLabs:  "BL <SPEAKER TAG>"  — e.g. "BL LAWYER", "BL MILLER-MARS", "BL JPL SCIENTIST".
The tag after the prefix must match the speaker tag in the script / voices.yaml exactly (case-insensitive).

    set ELEVENLABS_API_KEY=sk_...        # the key needs the "Voices: read" permission for this one script
    python voices_sync.py                # show what would change
    python voices_sync.py --write        # write the IDs into voices.yaml (comments and fx chains untouched)
    python voices_sync.py --prefix LL    # another show's prefix

Only speakers whose eleven_voice is currently null are filled unless --force is given.
"""
import os, sys, re, argparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rp import script as S

HERE = os.path.dirname(os.path.abspath(__file__))


def fetch_voices():
    import requests
    k = os.environ.get('ELEVENLABS_API_KEY')
    if not k:
        sys.exit('set ELEVENLABS_API_KEY in your environment (never in a file)')
    out, page = {}, None
    while True:
        r = requests.get('https://api.elevenlabs.io/v2/voices', headers={'xi-api-key': k},
                         params={'page_size': 100, **({'next_page_token': page} if page else {})}, timeout=60)
        if r.status_code != 200:
            # fall back to v1
            r = requests.get('https://api.elevenlabs.io/v1/voices', headers={'xi-api-key': k}, timeout=60)
            if r.status_code != 200:
                sys.exit(f'ElevenLabs said HTTP {r.status_code}: {r.text[:200]}\n'
                         f'(if 401: the key needs the "Voices: read" permission — edit the key in ElevenLabs settings)')
            for v in r.json().get('voices', []):
                out[v['name'].strip()] = v['voice_id']
            return out
        j = r.json()
        for v in j.get('voices', []):
            out[v['name'].strip()] = v['voice_id']
        page = j.get('next_page_token')
        if not j.get('has_more') or not page:
            return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--force', action='store_true', help='overwrite IDs that are already set')
    ap.add_argument('--prefix', default='BL')
    a = ap.parse_args()
    path = os.path.join(HERE, 'voices.yaml')
    text = S.read_text(path)
    voices = fetch_voices()
    by_tag = {}
    for name, vid in voices.items():
        m = re.match(rf'^{re.escape(a.prefix)}\s*[-·:]?\s*(.+)$', name, re.I)
        if m:
            by_tag[m.group(1).strip().upper()] = (name, vid)
    if not by_tag:
        print(f'no voices named "{a.prefix} <TAG>" in this account. Found: {", ".join(sorted(voices)) or "nothing"}')
        return
    # walk the voices: block; each speaker starts at 2-space indent "  TAG:" and has an eleven_voice line
    lines = text.split('\n'); cur = None; changed = []
    for i, ln in enumerate(lines):
        m = re.match(r'^  ([A-Z][A-Z0-9 \-]*):\s*$', ln)
        if m:
            cur = m.group(1).strip().upper(); continue
        m = re.match(r'^(\s+eleven_voice:\s*)(\S+)(.*)$', ln)
        if m and cur:
            current = m.group(2)
            if cur in by_tag and (current == 'null' or a.force):
                name, vid = by_tag[cur]
                if current.strip('"\'') == vid:
                    continue
                lines[i] = f'{m.group(1)}"{vid}"   # {name}'
                changed.append((cur, name, vid, current))
    for tag, name, vid, old in changed:
        print(f'{tag:14} <- {name:24} {vid}' + ('' if old == 'null' else f'   (was {old})'))
    missing = [t for t in by_tag if t not in {c[0] for c in changed}]
    unmatched = sorted(set(by_tag) - {re.match(r'^  ([A-Z][A-Z0-9 \-]*):', l).group(1).strip().upper()
                                     for l in lines if re.match(r'^  ([A-Z][A-Z0-9 \-]*):\s*$', l)})
    if unmatched:
        print('named in ElevenLabs but no such speaker in voices.yaml:', ', '.join(unmatched))
    if not changed:
        print('nothing to change')
        return
    if a.write:
        open(path + '.bak', 'w', encoding='utf-8').write(text)
        open(path, 'w', encoding='utf-8').write('\n'.join(lines))
        print(f'wrote {len(changed)} IDs to voices.yaml (backup voices.yaml.bak)')
    else:
        print('dry run — add --write to apply')


if __name__ == '__main__':
    main()
