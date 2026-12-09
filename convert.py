#!/usr/bin/env python3
"""Convert exported speaker batches with ElevenLabs speech-to-speech (and optionally clean them first with
ElevenLabs Audio Isolation). Same endpoint and payload shape as the Leela batch processor, but driven by the
export manifest, so each batch goes to its character's voice automatically.

    set ELEVENLABS_API_KEY=sk_...             # Windows cmd   (PowerShell: $env:ELEVENLABS_API_KEY="sk_...")
    export ELEVENLABS_API_KEY=sk_...          # mac/linux
    python convert.py episodes/ep01.blml [--isolate] [--only HOST,GUEST] [--dry-run]

Voice IDs come from voices.yaml:   LAWYER: {eleven_voice: "abc123", ...}
Batches without a voice ID are skipped with a note. Already-converted batches are skipped (delete the file in
build/<ep>/converted/ to redo one). Every batch from export_speakers.py is already under 5 minutes.

Then: python import_converted.py episodes/ep01.blml && python pipeline.py ... --reuse
"""
import sys, os, json, time, argparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rp import project as P
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
API = 'https://api.elevenlabs.io/v1'
MODEL_ID = 'eleven_english_sts_v2'
DEFAULTS = {'stability': 0.75, 'similarity_boost': 0.75, 'style': 0.0, 'use_speaker_boost': True}


def key():
    k = os.environ.get('ELEVENLABS_API_KEY')
    if not k:
        sys.exit('set ELEVENLABS_API_KEY in your environment (never in a file)')
    return k


def post_audio(url, path, data=None, retries=4):
    import requests
    for attempt in range(retries):
        with open(path, 'rb') as f:
            r = requests.post(url, headers={'xi-api-key': key(), 'Accept': 'audio/mpeg'},
                              data=data or {}, files={'audio': (os.path.basename(path), f, 'audio/wav')},
                              stream=True, timeout=600)
        if r.status_code == 200:
            return r
        wait = 5 * (attempt + 1)
        print(f"    HTTP {r.status_code}: {r.text[:160]} — retry in {wait}s")
        time.sleep(wait)
    return None


def isolate(src, dst):
    """ElevenLabs Audio Isolation: strips room, noise and hum; returns speech only."""
    r = post_audio(f'{API}/audio-isolation', src)
    if not r:
        return False
    with open(dst, 'wb') as out:
        for c in r.iter_content(8192):
            out.write(c)
    return True


def sts(src, dst, voice_id, settings):
    r = post_audio(f'{API}/speech-to-speech/{voice_id}/stream', src,
                   data={'model_id': MODEL_ID, 'voice_settings': json.dumps(settings),
                         'remove_background_noise': 'false'})
    if not r:
        return False
    with open(dst, 'wb') as out:
        for c in r.iter_content(8192):
            out.write(c)
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('script')
    ap.add_argument('--isolate', action='store_true', help='run Audio Isolation on each batch before conversion')
    ap.add_argument('--only', default='', help='comma-separated speakers to convert')
    ap.add_argument('--dry-run', action='store_true', help='show what would be sent; send nothing')
    a = ap.parse_args()
    ep = os.path.splitext(os.path.basename(a.script))[0]
    bdir = os.path.join(P.build_dir(HERE), ep)
    man_path = os.path.join(bdir, 'export', 'manifest.json')
    if not os.path.exists(man_path):
        sys.exit(f'no {man_path} — run export_speakers.py first')
    man = json.load(open(man_path, encoding='utf-8'))
    cfg = yaml.safe_load(open(os.path.join(HERE, 'voices.yaml'), encoding='utf-8'))
    voices = cfg['voices']
    gset = cfg.get('eleven', {}) or {}
    cdir = os.path.join(bdir, 'converted'); os.makedirs(cdir, exist_ok=True)
    idir = os.path.join(bdir, 'isolated'); os.makedirs(idir, exist_ok=True)
    only = {s.strip() for s in a.only.split(',') if s.strip()}
    if not a.dry_run:
        key()
    done = skipped = failed = 0
    for name, info in man['files'].items():
        spk = info['speaker']
        if only and spk not in only:
            continue
        v = voices.get(spk, {}) or {}
        vid = v.get('eleven_voice')
        src = os.path.join(bdir, 'export', name)
        dst = os.path.join(cdir, os.path.splitext(name)[0] + '.mp3')
        if not vid:
            print(f"skip {name:24} {spk}: no eleven_voice in voices.yaml"); skipped += 1; continue
        if os.path.exists(dst):
            print(f"done {name:24} {spk}: already converted"); skipped += 1; continue
        settings = {**DEFAULTS, **gset, **(v.get('eleven_settings') or {})}
        print(f"{'would send' if a.dry_run else 'sending'} {name:24} {spk:12} -> voice {vid}  ({info['duration']/60:.1f} min, {len(info['lines'])} lines)")
        if a.dry_run:
            continue
        send = src
        if a.isolate:
            iso = os.path.join(idir, name)
            if not os.path.exists(iso):
                print("    isolating…", end='', flush=True)
                if not isolate(src, iso):
                    print(" FAILED"); failed += 1; continue
                print(" ok")
            send = iso
        print("    converting…", end='', flush=True)
        if sts(send, dst, vid, settings):
            print(" ok"); done += 1
        else:
            print(" FAILED"); failed += 1
        time.sleep(1)
    print(f"\n{done} converted, {skipped} skipped, {failed} failed")
    if done:
        print(f"next: python import_converted.py {a.script}")


if __name__ == '__main__':
    main()
