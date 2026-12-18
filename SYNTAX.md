# BLML — Brent Lowell Markup Language (the one-page syntax card)

One line = one thing. Blank lines are ignored. Order is the timeline.

## Dialogue
```
SPEAKER: the line, on one line, no quotes
```
Speaker tags are UPPERCASE and must exist in `voices.yaml` (BRENT, BRENT-VLOG, JASON, ARTEMIS, LAWYER, GRAK, TECH, VAEL,
LURA, MILLER, MILLER-MARS, AYENET DEE, KRON, GCC, IRUN, JPL SCIENTIST, RANDO A, RANDO B). Spaces are fine in a tag.
Never wrap a line. Stage directions do not go in the line — they go in a `#` comment above it. Brent's "lol" is a word
in the line, said as one syllable ("loll"), never spelled out: `BRENT: It's a good mini. lol.`

## Comments
```
# anything — notes, stage directions, shot descriptions. Ignored by every tool.
```

## Pictures (four kinds)
```
[CUT name]          show shots/name.png from here until the next CUT or CARD. You generate it.
[CARD "text"]       full-frame title card drawn by the pipeline. No file. Replaces the picture. Paperwork, telegrams, the title.
[STAMP "text"]      the same text laid over the picture already on screen; the picture stays. Locations, time jumps, terminal text.
[OVERLAY name]      composite shots/overlays/name.png (transparent) onto the current picture. The title lettering.
```
A CUT or CARD with no dialogue under it shows for **0 seconds** unless it's followed by a `[PAUSE n]`. The checker warns.
What the picture *is* lives in `shots/library.yaml`, not here — the script only carries the name.

## Sound
```
[SFX name]          one-shot from sfx/library.yaml (or sfx/name.wav). Fires after the previous line ends.
[SFX 3d6]           dice: N copies of sfx/dM.wav, jittered. [SFX 1d20] is one die. Follow with a PAUSE.
[PAUSE 1.2]         insert silence (seconds). Room for an SFX, a beat, a card.
[MUSIC name]        start music/name.mp3 under the dialogue at -14 dB until the next MUSIC tag
[MUSIC stop]        fade it out
```

## Where tags fire
Tags fire at the boundary **after the line above them finishes**, so an SFX sits in the gap between two lines. If the
take didn't leave a gap there, add a `[PAUSE]` after the tag — nothing gets re-recorded.

## Recording
One take, all voices, in order. A full second of silence at every line change, and shorter pauses inside a line than
between lines — the aligner finds the line boundaries from the silences. Flub a line → just say it again; the aligner
keeps the *last* full match. Fix one line later → `retakes/L###.wav` where ### is the script's line number.

## Build
```
python shotcheck.py episodes/ep01-rough.txt --prompts   # image work order → build/ep01-rough/shotlist.md
python sfxcheck.py  episodes/ep01-rough.txt             # SFX/music shopping list
python pipeline.py  episodes/ep01-rough.txt takes/ep01.wav [--reuse] [--audio-only] [--backend pocketsphinx] [--min-sil 0.6]
```
Outputs in `build/ep01-rough/`: `mix.mp3`, `episode.mp4`, `episode.srt`, `cues.json`, `alignment.json` (lines flagged
MISSING/WEAK are the ones to re-record). `--reuse` skips re-transcribing an unchanged take, so iterating on cuts, SFX
and images is seconds, not minutes.

## Voices (ElevenLabs speech-to-speech)
```
set ELEVENLABS_API_KEY=sk_...                                   # once per terminal; never in a file
python export_speakers.py episodes/ep01-rough.txt takes/ep01.wav --clean   # per-speaker batches ≤4.5 min
python convert.py episodes/ep01-rough.txt [--only LAWYER,GRAK] [--dry-run]  # through each voice in voices.yaml
python import_converted.py episodes/ep01-rough.txt              # back to retakes/L###.wav
python pipeline.py episodes/ep01-rough.txt takes/ep01.wav --reuse          # remix
python convert_one.py takes/jason-lines.wav JASON [--stability 0.5] [--voice <id>]   # audition one file
```

## Iterating on images while recording
Images and audio are independent: a missing shot renders as a labelled placeholder, so build the whole episode before a
single image exists, then drop PNGs into `shots/` named exactly as the `[CUT name]` and rebuild with `--reuse`. Change a
cut's position in the script → rebuild; the picture moves with the audio because the cue sheet is in output time.
