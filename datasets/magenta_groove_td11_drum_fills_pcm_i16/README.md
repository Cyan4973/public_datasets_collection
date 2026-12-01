# Magenta Groove MIDI Dataset v1.0.0: TD-11 drum-fill audio, int16 stereo PCM

All 646 drum-fill performances of the Groove MIDI Dataset (GMD) v1.0.0 that
ship with audio. Professional drummers played short fills to a click track on a
Roland TD-11 electronic kit. Magenta recorded the module's synthesized stereo
audio output (44.1 kHz, 16-bit) and aligned it to the MIDI within 2 ms. Each
fill WAV becomes one sample: its complete PCM `data` chunk, interleaved L/R
little-endian int16, with unchanged bytes.

- Source: <https://magenta.tensorflow.org/datasets/groove>, archive
  `https://storage.googleapis.com/magentadata/datasets/groove/groove-v1.0.0.zip`
  (5,111,599,714 B, ETag `99db7e2a087761a913b2abfb19e86181`, generation
  1556582299849385, Last-Modified 2019-04-29).
- License: CC BY 4.0. The dataset page says: "The dataset is made available by
  Google LLC under a Creative Commons Attribution 4.0 International (CC BY 4.0)
  License." The archive's `groove/LICENSE` carries the CC BY 4.0 statement and
  `download.sh` checks it on every run.
- Citation (required): Jon Gillick, Adam Roberts, Jesse Engel, Douglas Eck,
  David Bamman. "Learning to Groove with Inverse Sequence Transformations."
  ICML 2019.

## Scope

| | |
|---|---|
| samples | 646 fills: drummer1 408, drummer7 234, drummer3 4 |
| selection | every `*_fill_*.wav` member. Excludes all 444 beat WAVs and all MIDI. info.csv has 647 fills; one (drummer2/session2/5_rock_130_fill_4-4) has no audio upstream |
| format | PCM, 2 ch, 44,100 Hz, 16 bit. Sizes from 287,856 to 6,752,998 B per WAV (about 1.6 s to 38 s), median 425,396 B |
| primary bytes | 340,226,444 B realized (170,113,222 int16 values; 143,026 to 3,369,240 values per sample, median 211,680) |
| download | about 255.1 MB of exact member byte ranges. The 5.1 GB zip is never fetched whole |

Styles span rock, funk, hiphop, afrocuban, punk, jazz, latin, neworleans, soul,
country, gospel, reggae and pop. All fills are 4/4. The index carries drummer,
session, style, bpm, split and the MIDI duration of each sample.

## How it works

`download.sh`:

1. Range-GETs the 64 KiB tail. It requires HTTP 206, the pinned total, ETag,
   generation and Last-Modified, and the ZIP64 end records pointing to the
   pinned central directory (offset 5,111,313,275, 286,341 B, 2,315 entries).
2. Range-GETs the exact central directory and checks its pinned SHA-256.
3. Re-derives `selection.tsv` (646 fills) and `evidence_members.tsv`
   (LICENSE, README, info.csv) and requires byte equality with the pinned
   tables.
4. Fetches the evidence members. It checks the CC BY 4.0 text and that the
   info.csv fills with audio are exactly the selected members.
5. Fetches each fill as one range, from its local header to the next member's
   local header (the archive has no data descriptors). It inflates the member
   with raw zlib, requires the exact end of the DEFLATE stream, the CRC-32 and
   the size, and fmt = (1, 2, 44100, 176400, 4, 16).

Every range bound is checked as an integer inside the archive. Every transfer
is capped at its range length with `--max-filesize`.

Validated WAVs are kept per member, so re-runs skip them. `FORCE_DOWNLOAD=1`
starts over.

`build.sh` re-checks CRC-32 and RIFF structure, then writes each data chunk
verbatim to
`samples/<id>/groove_td11_fill_pcm_s16_stereo/<drummer>__<session>__<stem>.bin`.
It also writes `index/<id>/samples.jsonl` and
`filtered/<id>/ingest_stats.json`. The WAVs have a `JUNK` chunk before `fmt `
and Logic/BWF chunks after `data` (`LGWV`, `ResU`, `cue `, `LIST`, `bext`,
with odd sizes padded), so the chunks are walked rather than assumed at
offset 44.

`verify.sh` re-walks every WAV with an independent RIFF parser. It requires
each sample to equal its data chunk byte for byte and recomputes every index
statistic from the stored int16 values. It also checks the CRC-32 pins, the
manifest totals and the floors.

Degeneracy policy, fatal in both build and verify: a constant sample, fewer
than 1,024 distinct values, more than 90% exact zeros, or L==R on more than 95%
of frames. Three flags are recorded in the index but are not fatal: near_silent
(peak |x| < 1,000), clipping (more than 0.1% of values at a rail) and
zero_majority (more than 50% exact zeros). The zero limit was first set at 50%,
but 9 genuine fills exceed it (maximum 0.624), always because of leading digital
silence before the first hit (probably the recording starts at the bar line and
the fill enters later; that reading is inferred, not documented upstream). Example:
drummer1/session2/146_gospel_120_fill_4-4 has 54,952 leading zero frames out of
88,200, then peaks of 12,155. These files are kept unchanged, with no trimming.

## Caveats

- The audio is the drum module's sample-based synthesis of a human
  performance, not a microphone recording of an acoustic kit.
- Breadth risk: the zlsim gate compares the output against the other 16-bit
  44.1 kHz audio families (Musopen Chopin, ESC-50, NSynth). The data is not
  altered to change that result.
- The audio WAV is often longer than info.csv's MIDI `duration` (by up to a
  few seconds of decay or tail). The index records both values; this is not
  treated as an error.
