"""Tiny grapheme-to-phoneme bridge for the pocketsphinx backend: words that are
not in CMUdict get pronunciations from espeak-ng's ASCII phonemes, mapped to
ARPAbet. Rough, but forced alignment only needs to be in the neighbourhood."""
import subprocess, re

TABLE = [
    ('tS', 'CH'), ('dZ', 'JH'), ('aI', 'AY'), ('aU', 'AW'), ('OI', 'OY'), ('eI', 'EY'), ('oU', 'OW'),
    ('i:', 'IY'), ('A:', 'AA'), ('O:', 'AO'), ('u:', 'UW'), ('3:', 'ER'), ('@L', 'AH L'), ('I2', 'IH'),
    ('e@', 'EH R'), ('i@', 'IY R'), ('U@', 'UH R'), ('a#', 'AH'), ('O@', 'AO R'), ('r-', 'R'),
    ('i', 'IY'), ('I', 'IH'), ('E', 'EH'), ('a', 'AE'), ('A', 'AA'), ('0', 'AA'), ('V', 'AH'), ('@', 'AH'),
    ('3', 'ER'), ('O', 'AO'), ('o', 'OW'), ('U', 'UH'), ('u', 'UW'), ('e', 'EY'),
    ('p', 'P'), ('b', 'B'), ('t', 'T'), ('d', 'D'), ('k', 'K'), ('g', 'G'), ('f', 'F'), ('v', 'V'),
    ('T', 'TH'), ('D', 'DH'), ('s', 'S'), ('z', 'Z'), ('S', 'SH'), ('Z', 'ZH'), ('h', 'HH'),
    ('m', 'M'), ('n', 'N'), ('N', 'NG'), ('l', 'L'), ('r', 'R'), ('j', 'Y'), ('w', 'W'), ('x', 'K'),
    ('?', ''), ('L', 'L'), ('R', 'R'),
]


import os, shutil

_CANDIDATES = ['espeak-ng', 'espeak', r'C:\Program Files\eSpeak NG\espeak-ng.exe',
               r'C:\Program Files (x86)\eSpeak NG\espeak-ng.exe']


def _exe():
    for c in _CANDIDATES:
        p = shutil.which(c) or (c if os.path.exists(c) else None)
        if p:
            return p
    return None


def espeak_phones(word):
    exe = _exe()
    if not exe:
        return ''
    out = subprocess.run([exe, '-q', '-x', '-v', 'en-us', word],
                         capture_output=True, text=True).stdout.strip()
    return out.split()[0] if out else ''


def to_arpabet(esp):
    s = esp.replace("'", '').replace(',', '').replace('%', '').replace('=', '').replace('_', '').replace('|', '')
    out, i = [], 0
    while i < len(s):
        for k, v in TABLE:
            if s.startswith(k, i):
                if v:
                    out.append(v)
                i += len(k)
                break
        else:
            i += 1
    return ' '.join(out)


def pronounce(word):
    return to_arpabet(espeak_phones(word))
