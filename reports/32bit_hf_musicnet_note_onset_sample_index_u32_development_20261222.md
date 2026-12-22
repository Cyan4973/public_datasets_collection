# MusicNet per-note onset sample index uint32 development

## Outcome

`hf_musicnet_note_onset_sample_index_u32` is accepted. It emits the native `start_time` column of every MusicNet note label. That column is the note onset as an integer index into the 44.1 kHz recording, from the authors' dynamic-time-warping score-to-audio alignment, verified by musicians. Each of the 330 recordings is one sample of little-endian uint32 values in published row order.

Nothing like it exists in the corpus yet. The existing music families are:
- symbolic MIDI pitch/velocity (`maestro_midi_notes`, u8);
- MusicXML pitch (`openscore_string_quartets_mscx_note_pitch_u8`);
- MIDI delta ticks (`mutopia_lilypond_midi_event_delta_ticks_u16`).

None stores absolute onset times aligned to audio. Strict v2 measures OK: the nearest family is `tr_train:metadata_epoch_u32` with fdist 0.355, d_bf 2.45, c_top3 0.267, and the best depth-3 ratio is 7.11 with `zl.delta_int`.

## Source and rights

- **Licence of record:** CC BY 4.0. The DataCite record for 10.5281/zenodo.5120004 ("MusicNet", v1.0, Thickstun / Harchaoui / Kakade) has this rightsList: "Creative Commons Attribution 4.0 International" (cc-by-4.0, SPDX). Its description covers `musicnet.tar.gz` with the 330 recordings and CSV note labels. `download.sh` re-fetches the record and checks the DOI, title, creators, licence and description.
- **Bytes:**
  - Source: the Hugging Face mirror `DreamyWanderer/MusicNet`, pinned at commit `15078b3037afe83bdcacb9cea14232e4debffd2b`. Only the `data/{train,test}/<id>.csv` label files are fetched (330 files, 54,813,276 B); the audio is never downloaded.
  - Pinning: each file is pinned by size and git blob SHA-1 in `sources.tsv`, and the tree listing must equal the pin exactly.
  - Licence tag: the mirror has none. CC BY 4.0 permits redistribution, and the manifest keeps the attribution and the ICLR 2017 citation.
- **Authenticity:** zenodo.org returns HTTP 403 from this network, so the upstream tarball could not be compared directly. Instead, 33 of the 330 pinned blobs are byte-identical to independent GitHub copies:
  - all 10 test files, including copies in the upstream `musicnet/test_labels/` layout in two repositories;
  - 23 train files.
- **Data content:** note annotations of public-domain or freely licensed performances. There is no personal data, and no credentials are used.

## Shape and conversion

- **Natural record:** one recording's label CSV (`start_time,end_time,instrument,note,start_beat,end_beat,note_value`, one row per note).
- **Conversion:** `int(start_time)` for each row, packed `<I` in stored row order. Nothing is re-sorted, filtered or imputed.
- **Not emitted:**
  - `end_time`, a near-sibling on the same lattice;
  - durations, which would be derived;
  - instrument and pitch codes;
  - score-beat floats;
  - note-value text.
- **Missing values:** a malformed header, a row without exactly 7 fields, a non-integer or negative time, `end_time < start_time`, or a value above the uint32 range is fatal in download, build and verify.

**Signal character:**
- Row order is non-decreasing in all 330 files (0 inversions).
- 50.7% of consecutive deltas are 0, because chord notes share an onset.
- The non-zero deltas are multiples of 512 plus or minus 1 (the alignment hop).
- Every value sits at residue 478 (1,008,797 values) or 477 (80,742) mod 512. The one exception is the first onset of recording 2117, which is 0.
- Recordings last 50 s to 1,050 s (median 347 s), and the global maximum is 46,292,446 (26 bits).

## Accepted output

- Samples: 330 (320 train + 10 test; the whole MusicNet population)
- Primary values: 1,089,540
- Primary bytes: 4,358,160
- Values per sample: minimum 301, median 2,821, maximum 11,381; 50 samples have fewer than 1,000 values
- Global maximum: 46,292,446. 99.9% of values are at least 2^16 and 19.2% are at least 2^24.
- Aggregate SHA-256 of the payloads, concatenated in sorted filename order: `0652b3a25ec61d4db37e51e696be061c30de14f8afe770ee79f851d3e5491851`
- Tightest recording-length margin (wav frames minus last onset): 4,656 frames

## Judge checks

- **Mechanics:** `tools/autocollect/gate.py` passes with no warnings. I ran `verify.sh` myself and it passes, rebuilding every payload byte for byte and checking every index field, the directory listing, the floors and the manifest totals. `build.sh` reads only the local pinned CSVs.
- **Bytes:** I decoded all 330 files with `struct`. I checked ranges, width use, monotonicity, delta histograms, residues mod 512 and duplicate payload hashes (none). A 64-byte range read of the `2191.wav` header shows IEEE float, mono, 44,100 Hz, block align 4. That confirms the sample-index unit and the `wav_bytes/4` length bound used in verify.
- **Rights:**
  - I re-fetched the DataCite record and confirmed CC BY 4.0 on the record that contains the labels.
  - I confirmed that Zenodo returns 403 from here.
  - I compared git blob SHA-1s with GitHub code-search and contents-API listings. All 10 test files match brontosaurusJH/HPNN-multipitch-estimation, marc-philipp-knechtle/amt-eval and wisrovi/TFM2022, and 23 train files plus 1 test file match Tejusmadan/BachProp. One application repository has locally edited copies of 1759 and 1819; the three other repositories agree with the pins for those files.
- **Novelty:** `novelty.py` (through a /tmp wrapper, because `--url` crashes on an existing malformed corpus URL) shows only self-matches for the mirror URL, the DOI and the terms musicnet / note onset / thickstun / DreamyWanderer. `--type music_note_onset_time` and the instrument line return no matches.
- **Breadth:** the driver's Strict v2 verdict is OK. No redundant series, sibling clones, fill warnings or interleave warnings.
- **Homogeneity and volume:** one unit, one lattice and one alignment process, with the population exhausted. The output is small (4.4 MB) because MusicNet has exactly 330 recordings, not because the scope was cut.
