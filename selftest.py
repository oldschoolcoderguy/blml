#!/usr/bin/env python3
"""Ten-second end-to-end check with no recording and no model: builds a synthetic take for episodes/example.blml
(one tone burst per word, 1.2 s silence between lines) plus a .words.json, runs pipeline.py with --backend words,
and checks that a mix, a video and an all-green alignment came out. Run it after touching rp/ or pipeline.py.

    python selftest.py
"""
import sys, os, json, subprocess, tempfile, shutil
import numpy as np, soundfile as sf
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from rp import script as S, project as P

def main():
    script = os.path.join(HERE, 'episodes', 'example.blml')
    lines = S.dialogue(S.parse(script))
    tmp = tempfile.mkdtemp(prefix='blml-selftest-')
    take = os.path.join(tmp, 'selftest.wav')
    sr, t, audio, words = 48000, 0.5, [np.zeros(24000)], []
    rng = np.random.default_rng(1)
    for l in lines:
        for w in l.words:
            n = int(sr * 0.28)
            audio.append(0.2 * np.sin(2 * np.pi * (140 + rng.integers(0, 60)) * np.arange(n) / sr) * np.hanning(n))
            words.append([w, round(t, 3), round(t + 0.28, 3)]); t += 0.28
            audio.append(np.zeros(int(sr * 0.05))); t += 0.05
        audio.append(np.zeros(int(sr * 1.2))); t += 1.2
    sf.write(take, np.concatenate(audio).astype('float32'), sr)
    json.dump(words, open(os.path.join(tmp, 'selftest.words.json'), 'w'))
    r = subprocess.run([sys.executable, os.path.join(HERE, 'pipeline.py'), script, take, '--backend', 'words'],
                       capture_output=True, text=True)
    out = os.path.join(P.build_dir(HERE), 'example')
    ok = r.returncode == 0
    rep = json.load(open(os.path.join(out, 'alignment.json'))) if os.path.exists(os.path.join(out, 'alignment.json')) else []
    flagged = [x for x in rep if x.get('flag')]
    checks = {'pipeline exit 0': ok,
              f'{len(lines)} lines aligned, 0 flagged': bool(rep) and not flagged and len(rep) == len(lines),
              'mix.wav written': os.path.exists(os.path.join(out, 'mix.wav')),
              'episode.mp4 written': os.path.exists(os.path.join(out, 'episode.mp4')),
              'cues.json written': os.path.exists(os.path.join(out, 'cues.json'))}
    for k, v in checks.items():
        print(('PASS ' if v else 'FAIL ') + k)
    if not all(checks.values()):
        print(r.stderr[-2000:])
    shutil.rmtree(tmp, ignore_errors=True)
    sys.exit(0 if all(checks.values()) else 1)

if __name__ == '__main__':
    main()
