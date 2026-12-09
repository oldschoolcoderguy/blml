#!/usr/bin/env python3
r"""Join every audio file in a folder, in alphabetical order, into one take.

    python join_takes.py takes\scene0-parts takes\scene0.wav
    python join_takes.py takes\scene0-parts takes\scene0.wav --gap 1.0     # add 1 s of silence between parts
    python join_takes.py takes\scene0-parts                               # -> takes\scene0-parts.wav

Takes .mp3 / .wav / .m4a / .flac / .ogg (mixed is fine); everything is decoded, resampled to one rate and
joined as mono WAV, so the pipeline sees a single clean take. Sorted by filename — name parts 01-, 02-, 03-
so the order is what you expect (plain alphabetical, so 10- would sort before 2-).
"""
import os, sys, argparse, subprocess, tempfile

EXTS = ('.mp3', '.wav', '.m4a', '.flac', '.ogg', '.aac', '.wma')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('folder')
    ap.add_argument('out', nargs='?')
    ap.add_argument('--gap', type=float, default=0.0, help='seconds of silence inserted between parts')
    ap.add_argument('--rate', type=int, default=48000)
    a = ap.parse_args()
    folder = os.path.abspath(a.folder)
    files = sorted(f for f in os.listdir(folder) if f.lower().endswith(EXTS))
    if not files:
        sys.exit(f'no audio files in {folder}')
    out = a.out or (folder.rstrip('\\/') + '.wav')
    print('joining, in this order:')
    for f in files:
        print('  ', f)
    inputs, filt = [], []
    for i, f in enumerate(files):
        inputs += ['-i', os.path.join(folder, f)]
        filt.append(f'[{i}:a]aformat=sample_fmts=fltp:sample_rates={a.rate}:channel_layouts=mono[a{i}]')
    chain = ''.join(f'[a{i}]' for i in range(len(files)))
    if a.gap > 0:
        # one silent source, inserted between every pair
        inputs += ['-f', 'lavfi', '-t', str(a.gap), '-i', f'anullsrc=r={a.rate}:cl=mono']
        g = len(files)
        chain = ''.join(f'[a{i}]' + (f'[{g}:a]' if i < len(files) - 1 else '') for i in range(len(files)))
        n = len(files) * 2 - 1
    else:
        n = len(files)
    filt.append(f'{chain}concat=n={n}:v=0:a=1[out]')
    cmd = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', *inputs,
           '-filter_complex', ';'.join(filt), '-map', '[out]', '-c:a', 'pcm_s16le', out]
    subprocess.run(cmd, check=True)
    dur = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', out],
                         capture_output=True, text=True).stdout.strip()
    print(f'wrote {out}  ({float(dur or 0):.1f}s)')


if __name__ == '__main__':
    main()
