# MusicNet per-note onset sample index (uint32)

**Draft recipe (staging).**

MusicNet (Thickstun, Harchaoui, Kakade, University of Washington, 2016) is a set
of 330 freely licensed classical recordings with over a million note labels.
The labels come from aligning reference scores to the recordings with dynamic
time warping, and trained musicians verified them. Each recording has a label CSV with one row per note:

```
start_time,end_time,instrument,note,start_beat,end_beat,note_value
4062,20446,41,71,0.0,0.989583333333,Quarter
```

`start_time` is the note onset as an integer index into the 44.1 kHz recording.
This recipe emits that column, and only that column, for every recording, as one
little-endian `uint32` sample per label file in the published row order.

## Source and rights

- **Licence of record:** CC BY 4.0. The upstream Zenodo record
  [10.5281/zenodo.5120004](https://doi.org/10.5281/zenodo.5120004) has this
  DataCite `rightsList`:
  `{"rights": "Creative Commons Attribution 4.0 International", "rightsIdentifier": "cc-by-4.0", "rightsIdentifierScheme": "SPDX"}`.
  Its description says: "MusicNet is a collection of 330 freely-licensed classical music recordings,
  together with over 1 million annotated labels ... We offer the MusicNet labels
  to the machine learning and music communities as a resource for training
  models". `download.sh` fetches the DataCite record again and checks the DOI,
  the title, the three creators, the cc-by-4.0 entry and the description.
- **Bytes:** the Hugging Face mirror
  [DreamyWanderer/MusicNet](https://huggingface.co/datasets/DreamyWanderer/MusicNet/tree/15078b3037afe83bdcacb9cea14232e4debffd2b/data),
  pinned to its single commit `15078b3037afe83bdcacb9cea14232e4debffd2b`.
  The mirror has no licence tag (no dataset card). Its `data/{train,test}/<id>.csv`
  files are the unmodified upstream MusicNet label CSVs:
  - the same 330 MusicNet ids, split 320 train and 10 test as in the upstream `musicnet.tar.gz`;
  - the same 7-column header.

  They are redistributed under the upstream CC BY 4.0 grant, which a mirror
  cannot narrow. Attribution: Thickstun, Harchaoui and Kakade. Please cite
  *Learning Features of Music from Scratch* (ICLR 2017).
- **Upstream not usable here:** zenodo.org returned HTTP 403 to this network
  (2026-12-22). Upstream, the labels also sit inside an ~11 GB tarball together
  with the audio. So the mirror files could not be byte-compared with the tarball.
  The evidence that they are unmodified is the id set, the split sizes, the header
  and the value structure. This rights chain is the main judgment point.
- **Never fetched:** the `.wav` files. `discover.sh` filters the HF tree listing to `*.csv`.
  The `.wav` byte sizes from the listing are kept in `sources.tsv`, but only as a bound
  on recording length.

## Files

| file | role |
|---|---|
| `discover.sh` | Documents how `sources.tsv` was resolved: HF tree API at the pinned commit, `*.csv` only, size + git blob SHA-1 (the tree `oid`; these are plain git files, not LFS) + matching wav size |
| `sources.tsv` | 330 rows: split, musicnet_id, path, size_bytes, git_blob_sha1, wav_size_bytes |
| `download.sh` | Steps: (1) fetch the DataCite record and the two tree listings, check the licence and require the listing to equal `sources.tsv`; (2) curl the 330 CSVs (54,813,276 B) with retries and resume; (3) check size, git blob id, header and the structure of every row, and write the local SHA-256 of each file to `downloads/<id>/label_sha256.tsv` |
| `build.sh` / `scripts/musicnet_labels.py` | Self-test, then `csv` parse, `int(start_time)`, `struct.pack('<I')`, one `.u32` per recording, `samples.jsonl` |
| `verify.sh` / `scripts/verify_onsets.py` | Independent byte-level parser plus `array('I')` re-derivation, byte-for-byte comparison, index and manifest checks |

Expected download: about 55.0 MB (54,813,276 B of CSV plus about 150 KB of JSON evidence).

## Output

- Series `note_onset_sample_index_u32` (primary, `native_numeric`, `uint32` LE).
  Path: `samples/hf_musicnet_note_onset_sample_index_u32/note_onset_sample_index_u32/<split>_<musicnet_id>.u32`.
- One sample per recording label file. Realized output: 330 samples,
  1,089,540 values, 4,358,160 bytes.
  - The total is small because the population is exhausted: MusicNet has exactly 330 recordings.
  - Notes per file: median 2,821, minimum 301, maximum 11,381. 50 files have
    fewer than 1,000 notes.
  - Every file is kept. There is no minimum-note filter, because the median is well above the 1,000-value floor.
- The index rows also carry these extra fields: `musicnet_id`, `split`,
  `source_path`, `source_git_blob_sha1`, `min`, `max`, `distinct_values`,
  `row_order_inversions`, `sha256`.

## Signal character (realized full build)

- The global maximum is 46,292,446 (26 bits), so the upper bytes of the uint32
  are used.
- start_time is non-decreasing in all 330 files (0 inversions in total). Chord
  notes repeat the same onset: 1727.csv has 6,580 notes and 2,149 distinct onsets.
- Onsets sit on the 512-sample alignment hop lattice, but the residue mod 512 is
  not a single class. Over all values: 478 → 1,008,797, 477 → 80,742, 0 → 1.
  So nothing requires exact multiples of 512, and `verify.sh` only reports the
  residues.
- The tightest recording-length margin (wav frames minus maximum onset) is
  4,656 frames.
- Row order is kept as published and never re-sorted. `verify.sh` reports the
  inversion count; it enforces only that the index agrees with the
  re-derivation.

## Not emitted

- `end_time`: a near-sibling of `start_time` on the same lattice.
- Durations: derived from the two times.
- `instrument` and `note` (MIDI codes), `start_beat`/`end_beat` (score-time
  floats) and `note_value` (text).

## Validation

- `download.sh` stops on any of these:
  - a DataCite licence or description mismatch;
  - a tree listing that differs from the pin;
  - a size or git blob mismatch;
  - a header other than the MusicNet header;
  - a row without exactly 7 fields, a non-integer time, or `end_time < start_time`.

  Files that fail the pin are removed.
- `verify.sh` checks:
  - the licence evidence again;
  - each payload, byte for byte, against an independent re-derivation;
  - every index field, and that the directory holds exactly the 330 expected files;
  - that no series is constant;
  - that each `max onset × 4 < wav_bytes` (MusicNet wavs carry 4 bytes per audio frame);
  - that the global maximum is at least 2^24;
  - the floors (at least 10,000 values, median at least 1,000 values);
  - that the manifest `sample_count` and `total_size_bytes` match the output.

## Risks

- **Rights chain:** the mirror has no licence tag. The rights argument rests on these
  being the unmodified upstream CC BY 4.0 objects (see above).
- **Strict v2:** a sorted integer stream, with heavy repeats and lattice structure,
  could sit near other sorted-coordinate families (genomic start positions,
  sorted indices). The bytes decide.
