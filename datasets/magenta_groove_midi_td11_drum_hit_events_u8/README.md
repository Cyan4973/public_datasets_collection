# magenta_groove_midi_td11_drum_hit_events_u8

Human drum-groove performances from the **Magenta Groove MIDI Dataset v1.0.0**
(Google LLC, CC BY 4.0). Ten drummers played a Roland TD-11 electronic kit to a
metronome, and the takes were released as Standard MIDI Files. This recipe
emits three native 7-bit MIDI data-byte streams as `uint8`, one sample per
beat-type MIDI file:

| series | source field | values | samples | bytes |
|---|---|---|---|---|
| `td11_hit_key_u8` | note-on data byte 1 (vel > 0), channel 10 | 22 raw TD-11 note numbers (22-59) | 168 | 333,173 |
| `td11_hit_velocity_u8` | note-on data byte 2 (vel > 0), channel 10 | 1-127 (125 distinct) | 168 | 333,173 |
| `td11_hihat_pedal_cc4_u8` | control change 4 value, channel 10 | 0-127 (115 distinct) | 130 | 376,319 |

Source: `https://storage.googleapis.com/magentadata/datasets/groove/groove-v1.0.0-midionly.zip`
(3,260,318 B, sha256 `651cbc52…dcc1e`, GCS generation 1556581090144519).
The licence is in the dataset page's License section and in the archive's own
`groove/LICENSE`, which `download.sh` checks.

## Selection

- Only the **503 beat files** (`info.csv` `beat_type == beat`) are used. The
  647 fills (median 16 hits) are excluded, never concatenated.
- **Per-record floor:** the median beat file has 443 hits, below the
  protocol's 1,000-value median floor. So a file enters a series only when it
  has at least 1,000 values *of that series*. That gives 168 files for
  key/velocity and 130 for CC4; 109 files are in both sets. The floor keeps
  the longer takes (about one minute or more) and skews the drummer mix
  toward drummer8, drummer1 and drummer5. See the manifest for the counts.
- Keys are **not remapped**. They are the TD-11's own zone numbers (head/rim,
  bow/edge, bell, pedal). The note map is from the Magenta page:
  36 kick; 38/40/37 snare head/rim/x-stick; 48/50, 45/47, 43/58 toms 1-3
  head/rim; 46/26 HH open bow/edge; 42/22 HH closed bow/edge; 44 HH pedal;
  49/55, 57/52 crash 1/2 bow/edge; 51/59/53 ride bow/edge/bell.

## Parsing

All files are SMF format 0, one track, 480 PPQ, with every channel message on
channel 10. Running status is honoured and is cancelled by meta and sysex
events (SMF 1.0); a data byte with no running status in effect is fatal.
Note-on with velocity 0 and 0x89 messages are note-offs and are skipped.
CC4 is its own event stream (runs of pedal-motion messages interleaved with
the notes), not one value per hit.

`scripts/groove_hits.py` (build) and `scripts/verify_hits.py` (verify) are
independently written SMF parsers. Each runs its own synthetic self-test,
which covers running status, multi-byte VLQs, sysex/meta, the note-off forms,
and negative cases. `verify.sh` re-derives every sample byte and checks the
index, the build-summary aggregate hashes, the manifest totals, the floors,
the TD-11 key set, constant/duplicate samples, and that no single value holds
80% or more of a series.

## Novelty and breadth

At authoring time the Strict v2 screen (`zlsim.py gate` on scratch samples)
gave a STRONG verdict with no redundant series and no sibling clones. The
nearest feature distances were key 0.37, velocity 0.19 and CC4 0.58, against a
clone threshold of 0.15. There is no fill warning: the per-series top-value
share is at most 0.49 per file and 0.24 in aggregate. The only other Groove
recipe, `magenta_groove_td11_drum_fills_pcm_i16`, holds the fills' 16-bit WAV
audio from the separate 5.1 GB archive, which is a different file set and a
different material. `maestro_midi_notes` is piano pitch/velocity.

## Run

```bash
bash staging/magenta_groove_midi_td11_drum_hit_events_u8/download.sh   # 3.26 MB
bash staging/magenta_groove_midi_td11_drum_hit_events_u8/build.sh
bash staging/magenta_groove_midi_td11_drum_hit_events_u8/verify.sh
```

Citation: Gillick, Roberts, Engel, Eck, Bamman, "Learning to Groove with
Inverse Sequence Transformations", ICML 2019.
