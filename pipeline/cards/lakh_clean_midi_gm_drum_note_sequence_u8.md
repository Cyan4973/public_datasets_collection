# Lakh MIDI Dataset clean_midi (Colin Raffel, CC BY 4.0): General-MIDI Percussion-Channel (ch. 10) Drum-Hit Key Sequence per Song (note-on key numbers in time order), UInt8

- Candidate id: `lakh_clean_midi_gm_drum_note_sequence_u8`
- Width: uint8
- Quantity: GM percussion key number (MIDI note 27-87: kick 35/36, snare 38/40, closed/open/pedal hi-hat 42/46/44, ride 51, crash 49, toms...) of every note-on with velocity>0 on MIDI channel 10, ordered by absolute tick then key number. One drum hit per value.
- Source: https://colinraffel.com/projects/lmd/
- Resources: http://hog.ee.columbia.edu/craffel/lmd/clean_midi.tar.gz
- License: CC-BY-4.0
- License evidence: https://colinraffel.com/projects/lmd/
- License quote: The Lakh MIDI Dataset is distributed with a CC-BY 4.0 license
- Natural record: One MIDI file (one song arrangement) in clean_midi/<artist>/<title>.mid. Sample = the full time-ordered percussion-channel note-on key sequence of that file. Only files whose drum track has >=1000 hits are kept, a per-record size criterion that is not concatenation.
- Estimated samples: 10,000
- Estimated primary values: 20,000,000
- Estimated download bytes: 234,283,029
- Estimated primary bytes: 20,000,000
- Decode path: curl the single tar.gz (Content-Length 234,283,029, Last-Modified 2016-08-09; pin size and sha256). Stream it with Python tarfile/gzip (stdlib). For each .mid member, parse SMF by hand: MThd, then MTrk chunks, VLQ delta times, running status, meta FF type len, sysex F0/F7 len. Collect (abs_tick, key) for 0x9n events with n==9 and velocity>0 across all tracks. Sort by (tick, key) and write the keys as raw uint8. Skip corrupt files and files without a drum track. Self-test the parser on synthetic SMF bytes.
- Novelty kind: new_quantity
- Measurement type: midi_percussion_note_events
- Instrument line: general_midi_sequenced_drum_tracks
- Archive collection: lakh_midi_dataset_columbia
- Novelty evidence: novelty.py --url clean_midi.tar.gz and --terms lakh/clean_midi: no URL, recipe, registry, ledger or downstream match. The only midi_note_events member is maestro_midi_notes (local) plus downstream midi_note_pitch_u8 and midi_note_velocity_u8: solo-piano Disklavier pitch and velocity over an 88-key range. The GM percussion channel is a different process: ~60 categorical drum codes dominated by 42/36/38/35/54/51 with strong bar-periodic motifs. A 4 MB prefix probe gave H0 4.00 and zlib 9.25x / lzma 10.8x, against piano pitch streams that compress about 1.5-2x. magenta_groove_td11_drum_fills_pcm_i16 is drum audio PCM at 16-bit, not symbolic. The modarchive tracker rejection concerned module rights, not this source.
- Homogeneity: One quantity: GM channel-10 key numbers, one lattice (0-127, in practice 27-87), one generation process (sequenced MIDI arrangements). No velocity or other channel is mixed in. Emit velocity nowhere, or keep it out entirely to avoid a sibling series. Files with nonstandard drum maps on ch.10 are rare and stay inside the same code space.
- Risks: (1) Rights: the dataset license is CC BY 4.0 from the compiler. The MIDI files are web-scraped amateur transcriptions of copyrighted songs, and clean_midi filenames name artists and titles. A judge may question the underlying rights. Mitigation: only drum key numbers are emitted (no melody or lyrics), with attribution to Raffel 2016. (2) Duplicate arrangements of the same song (Title.1.mid etc.) exist. A builder could keep one per artist/title. (3) Very high compressibility (~9-11x). It is new, but zlsim may sit near low-entropy event-label families (physionet_mitbih_annotation_codes_u8, uci_mhealth_activity_state_u8), though those are run-dominated, not periodic multi-symbol motifs. (4) Median drum-hit count in the probe was 1163, so the >=1000-hit filter drops about 40% of files. (5) The host is plain HTTP on a university server (hog.ee.columbia.edu). Use curl -C - resumable.
- Probe evidence: HEAD clean_midi.tar.gz: 200, Content-Length 234283029. One-byte range GET on lmd_full.tar.gz: 206. A 4,000,001-byte prefix of clean_midi.tar.gz was gunzipped and tar-walked with a stdlib SMF parser. Results: 331 complete .mid members, 14 with no drum track, 203 with >=1000 hits, median 1163 hits. Aggregate 445,028 drum keys, 67 distinct values, H0 4.001 bits; top keys 42 (26.6%), 54, 35, 36, 38, 51, 40, 44. zlib-9 ratio 9.25, lzma 10.83.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_8bit/scout.20261216_001329_920288.jsonl`).
