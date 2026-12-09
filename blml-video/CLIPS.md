# clip.py — video clips from one take

The radioplay turns one audio take into an episode. `clip.py` turns one VIDEO take into finished vertical clips,
using the same script format, the same aligner and the same recording rules.

```
python clip.py episodes/OU_F01.blml takes/OU_F01.mp4
python clip.py episodes/OU_F01.blml takes/OU_F01.mp4 --audio takes/OU_F01.wav   # separate mic, synced automatically
python clip.py ... --reuse            # skip transcription; rebuilds take about a minute
python clip.py ... --only H2 --rev 2  # one variant, file names end _rev2
```

Outputs in `build/<script>/`: `<script>_<variant>_rev<N>.mp4` per variant (also copied to `exports/`), an `.srt`
and `.ass` beside each, `alignment.json` (the flagged lines), and `clips.json` (where every line came from in the take).

## Tags added for clips

```
[FORMAT 9:16 captions=on tighten=0.15]   shape (9:16, 1:1, 4:5, 16:9), burned-in captions, gap kept between lines
[VARIANT name]                           start a variant; one output file per variant
[BODY]                                   everything after this is shared by every variant
[CAM]  /  [CAM zoom=1.15]                picture = the take's own video, optionally punched in
[CUT name]                               picture = shots/name.png|jpg|mp4 while the take's sound carries on
[STAMP "text"]  /  [STAMP off]           text over the picture until the next STAMP; {runtime} = the clip's length
[PAUSE 1.0]                              hold the last frame in silence
```

A tag applies from the next dialogue line. Lines before the first `[VARIANT]` are shared too, and play first.
`[CARD]`, `[OVERLAY]`, `[SFX]` and `[MUSIC]` are not supported in clips yet; the build says so and carries on.

## What it does with the take

Each line is located by the word aligner and snapped into real pauses, exactly as in the radioplay. Then each line is
trimmed to its speech and the gaps are closed to `tighten` seconds. A line read twice keeps only its last clean
reading. With `--audio`, the separate recording is matched to the camera's sound by cross-correlation and replaces it;
a clap at the start of the take makes the match certain.

## Not done yet

Word-accurate caption timing (groups are timed proportionally inside each line), per-speaker `fx` chains,
`--partial`, and retakes.
