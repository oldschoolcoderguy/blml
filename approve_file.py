#!/usr/bin/env python3
r"""approve_file.py <path-to-draft> — the Explorer right-click "Approve as canon".

Takes candidates\<kind>\<name>-NN.<ext>, works out kind / name / NN and calls tidy.approve. Anything else is refused
with a reason: an approved file (already canon), a _retired file (history), a file outside candidates\.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tidy


def main():
    if len(sys.argv) < 2:
        sys.exit('usage: approve_file.py <draft>')
    p = os.path.abspath(sys.argv[1])
    folder, fn = os.path.split(p)
    base, ext = os.path.splitext(fn)
    kind = os.path.basename(folder)
    parent = os.path.basename(os.path.dirname(folder))
    if parent.lower() != 'candidates' or kind not in tidy.KINDS:
        if os.path.basename(folder) == '_retired':
            sys.exit(f'{fn} is in _retired: history, not a draft. Copy it to candidates\\<kind>\\ as <name>-NN first.')
        if kind in tidy.KINDS and True:
            sys.exit(f'{fn} is already canon (it is in {kind}\\).')
        sys.exit(f'{p}\nis not in candidates\\shots, refs, sfx or music; nothing to approve.')
    what, name, tag = tidy.classify(base, tidy.known_names(kind))
    if what != 'draft':
        sys.exit(f'{fn}: no script or registry names "{base}" minus a draft suffix; rename it <known-name>-NN first.')
    tidy.approve(kind, name, tag.lstrip('v'))
    print(f'\n{name} is now canon in {kind}\\.')


if __name__ == '__main__':
    main()
