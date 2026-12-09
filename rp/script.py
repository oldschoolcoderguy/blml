"""Parse the tagged script format (BLML).

    # comment lines start with '#'
    [CUT shot-name]            image change; shot-name.png/.jpg in shots/
    [CARD "text on a card"]    title card: full frame, rendered text, replaces the picture; counts as a cut
    [STAMP "text"]            overlay: the same text stamped onto the picture currently on screen; the shot stays
    [OVERLAY name]             composite shots/overlays/name.png (transparent) onto the current picture; the shot stays
    [SFX name]                 one-shot sound; name.wav/.mp3 in sfx/
    [SFX 10d6]                 dice: built from one recorded die (sfx/d6.wav) — n tumbling copies
    [PAUSE 1.5]                insert 1.5 s of silence here in the output (room for an SFX, a beat)
    [MUSIC name]               start a music bed (music/name.wav|mp3) under the dialogue from here
    [MUSIC stop]               fade the bed out here
    SPEAKER:  dialogue text    a dialogue line (speaker tag must match voices.yaml)

Video clips (clip.py) add four tags; the radioplay pipeline parses them and ignores them:
    [FORMAT 9:16 captions=on tighten=0.15]   output shape, burned-in captions, gap left between lines (s)
    [VARIANT name] ... [BODY]  one output file per variant: the variant's lines, then everything after [BODY]
    [CAM] / [CAM zoom=1.15]    the picture is the take's own video, optionally punched in
    [STAMP off]                clear the stamp

Every non-blank line is one of the above. Dialogue may not wrap; one line = one line.
"""
import re
from dataclasses import dataclass, field

TAG_RE = re.compile(r'^\[(CUT|CARD|STAMP|OVERLAY|SFX|PAUSE|MUSIC|FORMAT|VARIANT|BODY|CAM)\s*(.*?)\]\s*$', re.I)
SPK_RE = re.compile(r'^([A-Z][A-Z0-9_\- ]{0,30}):\s*(.+)$')
WORD_RE = re.compile(r"[a-z0-9']+")


@dataclass
class Line:
    kind: str                 # 'dialogue' | 'cut' | 'card' | 'stamp' | 'overlay' | 'sfx' | 'pause' | 'music'
    idx: int                  # index in the parsed list
    src_line: int             # line number in the source file
    speaker: str = ''
    text: str = ''
    arg: str = ''
    words: list = field(default_factory=list)   # normalized words (dialogue only)
    start: float = None       # filled by the aligner (seconds)
    end: float = None


def line_key(speaker: str, text: str) -> str:
    """Six hex chars that identify a line by WHO says WHAT, not by where it sits in the file. Retakes are named
    L<src_line>-<key>.wav and matched on the key, so renumbering the script never mis-assigns a voice; changing a
    line's words retires its retake (it was recorded for other words)."""
    import hashlib
    return hashlib.sha1((speaker.strip().upper() + '|' + ' '.join(norm_words(text))).encode()).hexdigest()[:6]


def norm_words(text: str):
    t = text.lower().replace('’', "'")
    # spell out a few things the ASR tends to write differently
    t = t.replace('&', ' and ')
    return WORD_RE.findall(t)


def parse(path: str):
    lines = []
    with open(path, encoding='utf-8') as f:
        for n, raw in enumerate(f, 1):
            s = raw.strip()
            if not s or s.startswith('#'):
                continue
            m = TAG_RE.match(s)
            if m:
                kind, arg = m.group(1).lower(), m.group(2).strip()
                if kind in ('card', 'stamp'):
                    arg = arg.strip('"').strip("'")
                lines.append(Line(kind=kind, idx=len(lines), src_line=n, arg=arg))
                continue
            m = SPK_RE.match(s)
            if m:
                spk, text = m.group(1).strip(), m.group(2).strip()
                lines.append(Line(kind='dialogue', idx=len(lines), src_line=n,
                                  speaker=spk, text=text, words=norm_words(text)))
                continue
            raise SystemExit(f'{path}:{n}: cannot parse line: {s!r}\n'
                             f'  expected SPEAKER: text, or [CUT x] / [CARD "x"] / [STAMP "x"] / [OVERLAY x] / [SFX x] / [PAUSE n] / [MUSIC x]')
    if not any(l.kind == 'dialogue' for l in lines):
        raise SystemExit('script has no dialogue lines')
    return lines


def dialogue(lines):
    return [l for l in lines if l.kind == 'dialogue']
