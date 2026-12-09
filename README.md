# BLML and the radioplay toolkit — portable export

What it is, how it works, and how to start a second project with it. Written from the Brent Lowell build as of
9 Dec 2026; the code in `toolkit/` is the same code that folder runs, with the show-specific names scrubbed from the
docstrings and neutral templates in place of the show's config. Nothing in the code knows about any particular show:
speakers come from `voices.yaml`, pictures from `shots/shots.yaml`, sounds from `sfx/`, and the script from a `.blml` file.

## 1. The idea in one paragraph

One performer records every voice in one take, reading the script in order with a beat of silence between lines. The
toolkit transcribes the take, aligns the transcript to the script word by word, snaps each line boundary into a real
pause, and from that alignment it does everything else: cuts the take into lines, applies a per-speaker filter chain,
drops sound effects and music into the gaps the script marks, lays still images over the audio at the cuts the script
marks, and writes an MP3, an MP4 with subtitles, and a cue sheet. Other voices are produced by sending each speaker's
lines through ElevenLabs speech-to-speech, which keeps the performance and swaps the timbre, and the converted lines
come back as per-line retakes the mixer prefers over the raw read. Images are generated separately from a work order
the toolkit writes, using a canon registry so the same object looks the same every time, and a missing image renders
as a labelled placeholder so you can build the whole episode before a single picture exists. The take is the truth:
when the performer goes off script, a conform sheet shows what was actually said next to the script so the script is
edited to the take instead of re-recording.

## 2. BLML — the script format

One line is one thing. Blank lines are ignored. Order is the timeline. Any file extension works; `.blml` is the convention.

```
SPEAKER: the line, on one line, no quotes       dialogue; SPEAKER (uppercase, spaces allowed) must exist in voices.yaml
# anything                                       comment / stage direction / shot description; ignored by every tool
# refs: host, prop                               directly after a [CUT]: canon tags to attach to that shot's prompt

[CUT name]           show shots/name.png from here until the next CUT or CARD
[CARD "text"]        full-frame title card the pipeline draws itself (no file): paperwork, telegrams, titles
[STAMP "text"]       the same text laid over the picture already on screen; the picture stays
[OVERLAY name]       composite shots/overlays/name.png (transparent) onto the current picture

[SFX name]           one-shot from sfx/name.wav (or an entry in sfx/library.yaml); fires in the gap after the line above
[SFX 3d6]            dice: three copies of sfx/d6.wav, jittered; any NdM works if sfx/dM.wav exists
[PAUSE 1.2]          insert that many seconds of silence (room for an SFX, a beat, a card)
[MUSIC name]         start music/name.wav|mp3 under the dialogue at music_gain_db until the next MUSIC tag
[MUSIC stop]         fade it out
```

Rules that follow from how the aligner works: never wrap a dialogue line; stage directions go in a comment above the
line, not in it; a CUT or CARD with no dialogue under it shows for zero seconds unless a `[PAUSE]` follows it (the
checker warns). Tags fire at the boundary after the line above them finishes, so if the take left no gap there, add a
`[PAUSE]` after the tag rather than re-recording. What a picture *is* lives in `shots/shots.yaml`; the script carries
only the name.

## 3. Folder layout

```
<project>/
  radioplay/                the toolkit; inputs live beside pipeline.py by name
    pipeline.py conform.py shotcheck.py export_speakers.py convert.py import_converted.py
    retake_speaker.py join_takes.py convert_one.py voices_sync.py
    rp/                     the library: script.py align.py mix.py render.py project.py g2p.py
    project.yaml            where output goes; video rhythm defaults
    voices.yaml             every speaker: fx chain, gain, ElevenLabs voice ID; mix-wide settings
    episodes/  ep01.blml    the master script (there is one; candidates live elsewhere)
    takes/     ep01.wav     the performer's read (WAV, always; MP3 erases the noise floor)
    retakes/   L031-a442b5.wav   per-line replacements, converted or recorded by someone else
    sfx/       name.wav + library.yaml
    music/     name.wav
    shots/     name.png + shots.yaml (prompts, sets, crops) + overlays/
    refs/      tag.png + refs.yaml (the canon registry)
  build/       <episode>/   everything generated: mix, mp4, srt, cues.json, alignment.json, shotlist.md,
                            prompts.json, conform.md, export/, converted/, frames/   (keep it out of Dropbox)
  exports/                  timestamped copies of every finished mix and video
  candidates/               anything unapproved: images, sounds, old scripts
```

Approving something means moving it into the pipeline folder under the exact name the script or registry uses.

## 4. The build

```
python pipeline.py episodes/ep01.blml takes/ep01.wav                 # full build: transcribe, align, mix, video, export
                                       --audio-only                   # no video
                                       --partial [--until N]          # the take covers only the start of the script;
                                                                      #   stop at the last line that really matched (or at script line N)
                                       --reuse                        # skip transcription (cached per take file)
                                       --min-sil 0.55 --no-snap       # line-change pauses shorter than 0.9 s / disable snapping
                                       --backend whisper|pocketsphinx|words   # words = read takes/<take>.words.json
                                       --rhythm hold|beat|speaker --max-hold 8 --push 0.06   # video cutting
```

Stages, in order. Transcribe (faster-whisper by default, cached as `build/asr-<hash>-...json`). Align: longest common
subsequence of the script's words against the transcript's, per-line hit counts, lines under 60% matched flagged WEAK
and unmatched ones MISSING. Snap: `silencedetect` finds every stretch of speech; script lines are assigned to runs of
them by dynamic programming, so every cut lands in a real pause even where the ASR was sloppy. Mix: each line's
segment (or its retake), the speaker's `fx` chain, crossfades, SFX and music at the tag positions, loudness. Render:
each hold becomes a clip from its image with a slow push, cards and stamps are drawn, clips are concatenated with the
mix. Export: timestamped copies to `exports/`.

`alignment.json` is the per-line report; the terminal prints the flagged lines. `cues.json` is the cue sheet in output
time, which is why retakes of a different length don't move the cuts.

## 5. Recording rules

WAV end to end. One take, all voices, in order. A full second of silence at every line change and shorter pauses
inside a line than between lines; this is the only rule the snapping needs. Flub a line: say it again; the aligner
keeps the last full match. Record in parts if you like and join them (`join_takes.py takes/ep01-parts takes/ep01.wav
--gap 1.0`). Mic about four inches from the source for small sounds, farther for loud ones; thirty seconds of room
tone per setup.

## 6. Conforming the script to the take

Performers go off script. After any build that flags lines:

```
python conform.py episodes/ep01.blml takes/ep01.wav      -> build/<ep>/conform.md
```

Each flagged line is shown next to what the recording actually contains in that stretch; stretches of speech that match
nothing in the script are listed as unscripted; the whole transcript follows in ten-second blocks. Edit the script to
match, rebuild with `--reuse` (seconds), repeat until nothing is flagged. Re-record only when the audio itself is bad.
Do this before converting voices, not after: conversion costs credits and a line whose words change retires its retake.

## 7. Retakes and other voices

A retake is a WAV for one line, named `L<src line>-<key>.wav` where the six-character key hashes the speaker and the
words. The mixer matches on the key, not the line number, so renumbering the script never puts a voice on the wrong
line, and changing a line's words retires its retake (the build warns and lists the stale files). Hand-made
`L###.wav` files, keyed by line number only, still work and are fragile in the obvious way. Delete a retake to fall
back to the raw read.

Three ways retakes get made:

Someone else records a speaker's lines. `retake_speaker.py episodes/ep01.blml GUEST --sheet > takes/guest-lines.txt`
prints their read sheet; they read it in order with a second between lines; `retake_speaker.py episodes/ep01.blml
GUEST takes/guest.wav` aligns it and writes the retakes.

ElevenLabs speech-to-speech. `export_speakers.py episodes/ep01.blml takes/ep01.wav --clean` slices the aligned take
into per-speaker batches under 4.5 minutes (`--clean` denoises and levels them first); `convert.py episodes/ep01.blml
[--only GUEST] [--isolate] [--dry-run]` sends each batch through the speaker's `eleven_voice`; `import_converted.py
episodes/ep01.blml` cuts the results back into retakes. Converting by hand on the ElevenLabs site works too: save the
results into `build/<ep>/converted/` under the same basenames. The API key is read only from `ELEVENLABS_API_KEY`;
`voices_sync.py --write` fills the IDs from your voice library by name. `convert_one.py takes/x.wav GUEST` auditions
one file through one voice, which is how you cast.

Once a speaker is converted, drop any pitch shift (`asetrate`/`atempo`) from its `fx`; the new voice has its own pitch.

## 8. Pictures

`shotcheck.py episodes/ep01.blml --prompts` is the image work order. For every `[CUT]` in script order it reports
whether the image exists and whether the shot has a prompt, and writes `build/<ep>/shotlist.md` with the complete
prompt for each shot and the dialogue that plays over it, plus `prompts.json` for a batch generator.

A complete prompt is assembled from `shots/shots.yaml`: the `style` line (the look, pasted verbatim), the shot's `set`
text (a location block), the shot's own `prompt`, and one sentence per canon tag. Tags come from `refs/refs.yaml`,
the registry of recurring things: one tag, one approved reference image, one sentence, and `match` words that pull the
tag in automatically when they appear in a prompt. A shot can name tags (`refs:` in the yaml, or `# refs:` right after
the `[CUT]` in the script) and refuse them (`norefs:`, needed for the shot a reference is cropped from). The work order
lists what to ATTACH for each shot and flags tags with no image yet. Rule: once a tag has an image, the image is canon
and the sentence is rewritten to describe it, not the other way round.

Workflow that keeps a series consistent: approve the establishing shot of a set first, crop recurring people and
objects out of it as references, generate the other shots of that set in one session with the establishing shot
attached, derive close-ups as crops rather than new generations, and fix a wrong detail with a localized edit.

## 9. Video rhythm

A still per cut is a slideshow; the renderer has three ways to cut, set in `project.yaml` (`video:`) or per build.
`hold`: one picture per `[CUT]` with a slow push. `beat`: any hold longer than `max_hold` seconds alternates wide,
insert, wide, next insert, where inserts are crops of the same painting, cutting on the nearest line boundary.
`speaker`: cut to the speaker's crop on every speaker change and keep the beat running inside anything longer than
`max_hold`, so long lines go crop, wide, crop. Crops are declared per shot in `shots.yaml` (`crops:` as x, y, w, h
fractions; `faces:` mapping speaker to crop); a shot with none falls back to left/right/center zooms. Eight seconds
reads like film, six like a sitcom. `push: 0` for dead still.

## 10. Setting up a new project

1. Copy `toolkit/` to `<project>/radioplay/`. Create `<project>/build/`, `exports/`, `candidates/`.
2. `pip install -r requirements.txt` and have `ffmpeg` on the PATH. Offline alignment instead of whisper:
   `pip install pocketsphinx` and use `--backend pocketsphinx`. `python selftest.py` proves the install in ten seconds
   with no recording and no model.
3. Edit `voices.yaml`: one entry per speaker tag you'll use. Leave `eleven_voice: null` for the performer's own voice.
4. Edit `shots/shots.yaml`: write the `style` line first (it is the show's look; everything inherits it), then sets,
   then shots as the script names them. Start `refs/refs.yaml` with the recurring people and objects.
5. Write `episodes/ep01.blml`. `episodes/example.blml` is a working one-minute example; build it against any WAV to
   see the placeholders, cards and stamps render.
6. Record, `pipeline.py ... --partial`, `conform.py`, fix the script, `--reuse`, convert, drop images in, rebuild.
7. The repo is upstream for the code. A project keeps its own copy beside its config; refresh it with
   `.\sync.ps1 <project>\radioplay`, which copies the `.py` files and this README and touches nothing else.

Secrets: never in a file. `set ELEVENLABS_API_KEY=...` per terminal (PowerShell: `$env:ELEVENLABS_API_KEY="..."`).

## 11. What was learned building the first one

The alignment is only as good as the pauses; one rule, "pauses between lines longer than pauses inside a line," does
more than any model upgrade. MP3 takes look gated because the encoder erases the floor; WAV always. `--partial`
without `--until` guesses the end of the take from the last line that really matched, and a stray word match on a
later line used to fool it, so it now requires a solid match; override it when it guesses wrong. Retakes keyed by
line number broke the first time the script was edited above them, hence the content key. Building SFX by layering
real recordings beats prompting a generator for them; dice are real dice on real surfaces. The fixed-interval
heartbeat for video felt mechanical; cuts on speaker change with a ceiling felt like editing. Nothing on screen may
describe the thing the next picture reveals.
