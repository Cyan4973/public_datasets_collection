# Magenta Groove MIDI Dataset v1.0.0 (Google, CC BY 4.0): Human Drum-Kit Performances Recorded on a Roland TD-11 Electronic Kit. Native SMF Per-Hit Event Bytes in Time Order. Three series: (1) Drum-hit key number (raw TD-11 note numbers 22-59, not remapped to the paper's 9 classes), (2) note-on velocity (1-127), (3) hi-hat pedal position, MIDI control 4 (0-127), which the TD-11 records on each hit. One beat-type performance MIDI file with at least 1,000 hits per sample. UInt8

- Candidate id: `magenta_groove_midi_td11_drum_hit_events_u8`
- Width: uint8
- Quantity: Per-hit drum instrument key code, strike velocity and hi-hat foot-pedal openness of real drummers' grooves (10 drummers, 9 genres, metronome tempos). The key stream is motif-rich and low-cardinality, with periodic groove patterns. Velocity carries accent and dynamics structure. CC4 pedal position is a slowly varying continuous-controller state.
- Source: https://magenta.tensorflow.org/datasets/groove
- Resources: https://storage.googleapis.com/magentadata/datasets/groove/groove-v1.0.0-midionly.zip
- License: CC BY 4.0
- License evidence: https://magenta.tensorflow.org/datasets/groove
- License quote: The dataset is made available by Google LLC under a Creative Commons Attribution 4.0 International (CC BY 4.0) License.
- Natural record: One MIDI performance file (one drummer's take of one groove, from groove/drummerN/sessionM/*_beat_*.mid). Fills (647 files, median 271 bytes, only a few dozen hits each) fall below the 1,000-value median floor. They are excluded, not concatenated.
- Estimated samples: 210
- Estimated primary values: 1,000,000
- Estimated download bytes: 3,260,318
- Estimated primary bytes: 1,000,000
- Decode path: curl the 3.26 MB zip. Python zipfile then reads each .mid. A stdlib Standard MIDI File parser handles the MThd/MTrk chunks, variable-length delta times and running status. Emit note-on (0x99, vel>0) key and velocity bytes in time order. Emit control-change 0xB9 controller 4 data bytes in time order as a separate series. Keep files of beat type with at least 1,000 note-ons.
- Novelty kind: new_quantity
- Measurement type: drum_performance_hit_events
- Instrument line: roland_td11_electronic_drum_kit
- Archive collection: magenta_groove_midi
- Novelty evidence: There is no drum-performance measurement type in novelty.py --vocabulary. midi_note_events holds maestro_midi_notes (piano pitch/velocity) and openscore pitch. midi_event_delta_time holds Mutopia. novelty.py --type drum_performance_hit_events --archive magenta_groove returns 0/0. The only Groove recipe is magenta_groove_td11_drum_fills_pcm_i16, which holds the 16-bit WAV audio of the fills from the separate 5.1 GB groove-v1.0.0.zip. This candidate uses the separate MIDI-only zip, the beat files (not the fills), and symbolic event quantities rather than PCM, so it is a different file set and a different material. A similar Lakh clean_midi drum-key idea was screened out on rights grounds only (scraped third-party transcriptions). Groove MIDI is Google's own recorded performances under CC BY 4.0, which removes that failure.
- Homogeneity: One instrument (Roland TD-11), one capture process (human performance, MIDI channel 10), and one quantity per series. Keys are raw device note numbers, kept unmapped and stated as such. Velocity and CC4 are each native 7-bit MIDI data bytes. Fills are excluded, so every sample is a sustained groove.
- Risks: (1) The velocity series may be a Strict v2 clone of maestro_midi_notes or midi_note_velocity_u8. If so, the key and CC4 series should carry the recipe, and velocity should be dropped. (2) The volume is modest: about 420k beat-file hits in total, estimated at about 300-350k per series after the 1,000-hit filter. My estimate from central-directory sizes is 210 of 503 beat files over 8 KB. The builder must confirm the median of at least 1,000 values. (3) How often CC4 is emitted per hit, and whether it is interleaved before or after each note, must be confirmed on parse. The doc says the TD-11 records the pedal position on each hit, under control 4.
- Probe evidence: HEAD on the zip: HTTP 200, content-length 3260318. A 200 KB tail range GET was parsed as the ZIP central directory: 1,225 entries, 1,150 .mid files. Beat files: 503, totalling 5,067,164 bytes, median 5,161 bytes, 210 over 8,000 bytes. Fill files: 647, totalling 205,931 bytes, median 271 bytes. The Magenta page reports 445,494 hits over 815 minutes and gives the TD-11 note map. It also says: 'The TD-11 also records control changes specifying the position of the hi-hat pedal on each hit. We have preserved this information under control 4.'

Proposed by the autocollect scout on 2026-12-22 (transcript `.data/pipeline/logs/scout_8bit/scout.20261222_194326_154588.jsonl`).
