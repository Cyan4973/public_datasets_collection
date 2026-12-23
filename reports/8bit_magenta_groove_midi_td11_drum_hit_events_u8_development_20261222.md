# Magenta Groove MIDI TD-11 drum-hit events uint8: development report

## Outcome

Accepted `magenta_groove_midi_td11_drum_hit_events_u8`: three native 7-bit MIDI series stored as uint8, taken from the human drum-groove performances of the Magenta Groove MIDI Dataset v1.0.0.

- **Hit key:** the Roland TD-11 note number of each hit.
- **Hit velocity:** the strike velocity of the same hits.
- **Hi-hat pedal position:** the control change 4 (CC4) stream.

The only other Groove recipe, `magenta_groove_td11_drum_fills_pcm_i16`, stores 16-bit audio of the 647 fill takes, taken from the separate 5.1 GB archive. This recipe uses the MIDI-only archive and the 503 beat takes, and stores symbolic event values rather than PCM audio. `maestro_midi_notes` and the downstream `midi_note_pitch_u8` / `midi_note_velocity_u8` cover piano pitch and velocity. Drum-zone key codes and hi-hat pedal controller streams are new quantities to the corpus. Velocity is a known quantity on a new instrument.

## Source and rights

- **Source:** `https://storage.googleapis.com/magentadata/datasets/groove/groove-v1.0.0-midionly.zip`
  - 3,260,318 B
  - SHA-256 `651cbc524ffb891be1a3e46d89dc82a1cecb09a57c748c7b45b844c4841dcc1e`
  - GCS generation 1556581090144519
- **License:** CC BY 4.0.
  - The dataset page says: "The dataset is made available by Google LLC under a Creative Commons Attribution 4.0 International (CC BY 4.0) License."
  - The archive's own `groove/LICENSE` carries the same CC BY 4.0 text, and `download.sh` requires it.
- **Attribution:** Gillick et al., ICML 2019.
- **Access and privacy:** anonymous public bucket, no credentials, drummers anonymized.

## Shape and conversion

- **Natural record:** one beat-type performance MIDI file (`groove/drummerN/sessionM/*_beat_*.mid`). All files are SMF format 0, one track, 480 PPQ, with every message on channel 10.
- **Excluded fills:** the 647 fill files (median 16 hits) are excluded and never concatenated.
- **Hit key and velocity:** data byte 1 and data byte 2 of each note-on with velocity > 0. Velocity-0 note-ons and 0x89 messages are note-offs and are skipped.
- **CC4:** data byte 2 of every control change with controller 4. It is a separate pedal-motion stream, not one value per hit.
- **No transformation:** values are not remapped, widened or overlaid.
- **Per-record floor:** a file enters a series only with at least 1,000 values for that series. The unfiltered median beat file has 443 hits. The same kind of length threshold is accepted precedent (Pfam profiles under 50 positions, Rfam families under 1,000 hits). The kept files still hold 77% of all beat hits (333,173 of 433,886) and 77% of all beat CC4 values (376,319 of 488,777).
- **Parsers:** two separately written stdlib SMF parsers, one for build and one for verify, each with synthetic self-tests. The tests cover running status cancelled by meta/sysex events, VLQs up to 4 bytes, both note-off forms and truncation.

## Accepted output

| series | samples | values = bytes | min / median / max values | distinct | top value share |
|---|---:|---:|---|---:|---:|
| `td11_hit_key_u8` | 168 | 333,173 | 1,006 / 1,642 / 11,513 | 22 | 0.241 (38, snare head) |
| `td11_hit_velocity_u8` | 168 | 333,173 | 1,006 / 1,642 / 11,513 | 125 | 0.125 (127, module ceiling) |
| `td11_hihat_pedal_cc4_u8` | 130 | 376,319 | 1,000 / 1,832 / 16,056 | 115 | 0.203 (90, resting) |

- **Totals:** 466 primary samples, 1,042,665 bytes, median 1,689 values.
- **Aggregate SHA-256s:**
  - key `ab9d1f0163ffccb531d11bd2bd563dd29ee3e9e3c3c983abbf0e8cc6b524f2f6`
  - velocity `c47a9367d3c31e77c95cc9978f6cf019589ec2d792009da4396f58348449dc71`
  - CC4 `74ea55d2e2fedf98f5747d84024526f6f1039312275b335d9fc153ea913857d1`
- **Strict v2:** STRONG. Nearest families:
  - key: `tr_ood:pfam_seed_alignments_u8`, fdist 0.371
  - velocity: local Wyscout event-x percent, fdist 0.190, d_bf 0.037
  - CC4: `tr_ood:midi_note_velocity_u8`, fdist 0.579
- **Driver warnings:** no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh (run myself):**
  - both self-tests pass;
  - the second parser re-derives all 466 samples byte for byte;
  - index fields, sha256, min/max, build_summary aggregates and manifest totals all match.
- **Local-only build:** `build.sh` reads only the local, SHA-256-checked zip. There is no network I/O in build or verify.
- **Byte inspection (stdlib Python, all samples):**
  - key values are exactly the 22-number TD-11 map, with periodic groove motifs;
  - velocity runs 3-127; the most 127-heavy files are drummer6 rock takes with 98+ distinct values;
  - CC4 shows genuine pedal ramps around a resting value of 90;
  - two closed-pedal files reach 85% one value but keep 61+ distinct values.
- **Duplicates:** no two velocity files share any 24-value window (with at least 8 distinct values). The few shared CC4 windows are a generic "rest at 90, then ramp" gesture. No `eval_session` files are kept.
- **Parse cross-check against archive status counts:** 492,224 note-ons minus 45,912 at velocity 0 = 446,312, which equals 433,886 beat hits plus 12,426 fill hits.
- **License:** confirmed on the dataset page by WebFetch and in the archive's `groove/LICENSE`.
- **Novelty:**
  - `novelty.py --type/--instrument/--archive` returns 0/0/0.
  - `novelty.py --url` crashed on this host (ValueError: Invalid IPv6 URL), caused by a bracketed URL in another recipe; this is a tooling bug.
  - A manual grep of `datasets/` for magentadata/groove found only `maestro_midi_notes` (a different dataset) and the Groove fill-audio recipe.
  - Downstream MIDI families are MAESTRO piano only.
- **Volume:** sized to the population (the whole beat set above the per-record floor). The drummer skew toward drummer8/1/5 mirrors their share of total beat hits.
