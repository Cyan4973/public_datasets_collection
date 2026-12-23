# GuitarSet per-string f0 contour float64 development

## Outcome

Accepted `hf_guitarset_hexpickup_string_f0_contour_hz_f64` from the commit-pinned
`jhartquist/guitarset` Hugging Face Parquet repack of GuitarSet v1.1.0.

This is the corpus's first continuous musical pitch trajectory at any width. The
existing music and audio families hold other kinds of data:

- PCM waveforms
- symbolic MIDI note pitch and events
- note-onset sample indices
- perceptual or lossless codec internals

Here each value is an estimated fundamental frequency, in Hz, of one voiced
analysis frame of one guitar string.

## Source and rights

- Source: `https://huggingface.co/datasets/jhartquist/guitarset`, revision
  `4aca25487bef5cb0d2c4ec146218f9145402a776`.
  - 18 files `data/train/NNNN.parquet` (8,708,475,502 bytes, mostly embedded
    WAV audio).
  - 360 rows, written by parquet-cpp-arrow 24.0.0 (ZSTD, dictionary encoding,
    DATA_PAGE v1).
- Upstream: GuitarSet v1.1.0, Xi, Bittner, Pauwels, Ye, Bello (NYU MARL, ISMIR
  2018), Zenodo doi:10.5281/zenodo.3371780. Zenodo returns HTTP 403 from this
  network (re-confirmed by the judge for both `/records/3371780` and
  `/api/records/3371780`).
- License: CC BY 4.0.
  - The pinned repack `LICENSE` (sha256 `d90ba356…affb`) states the dataset
    "(audio + annotations) is a mirror of GuitarSet v1.1.0 … licensed under the
    Creative Commons Attribution 4.0 International License".
  - The card front matter has `license: cc-by-4.0`, and the body says "same as
    the upstream Zenodo distribution".
  - `download.sh` re-checks both statements by content.
- The repack's three errata fixes apply only to the `notes` column. `f0_by_string`
  is the upstream annotation.

## Shape and conversion

- **Natural record:** one GuitarSet track, i.e. one parquet row, one upstream
  JAMS file, about 30–40 s of playing.
- **Sample layout:** the `hz` leaf of `f0_by_string` (list of 6 per-string lists
  of `{t, hz}`, voiced frames only) for strings 0..5, concatenated in stored
  order, frames in time order within each string.
- **Storage:** raw little-endian IEEE-754 float64, bit-identical to the parquet
  DOUBLE values.
- **String boundaries:** `string_frame_counts` in the index records the six
  per-string lengths, so boundaries can be recovered. 354 of the 2,160 string
  lists are empty (string not played).
- **Acquisition:** 198 HTTP byte ranges totalling 14,120,268 bytes:
  - each file's footer (sha256-pinned)
  - per row group, the `track_id` and `hz` column chunks
  - offsets, sizes and `num_values` are re-derived from the footers and must
    equal `resources.tsv`.
- **Decoding:** a pure-stdlib Parquet reader (Thrift compact, RLE/bit-packed
  hybrid levels with max rep 2 / max def 6, PLAIN dictionary + RLE_DICTIONARY,
  ZSTD through the `zstd` CLI). Every row group must match:
  - level-slot count = `num_values`
  - rep/def histograms = footer `SizeStatistics`
  - decoded min/max = footer `Statistics`
  - exactly 6 string lists per track
  - no nulls other than empty string lists
- **Width:** upstream values are JSON reals with 6 significant digits. Only
  1.52% of values (1.05% of nonzero values) are exactly representable in
  float32, so float64 is the native type, not a widening.
- **Excluded:** the `t` frame lattice, `notes`, `chords`, `beats_s`, scalar
  metadata and all audio.

## Accepted output

- Source files / row groups / tracks: 18 / 90 / 360 (all)
- Primary samples: 360 (180 comp, 180 solo; 60 per player)
- Primary values: 3,214,786
- Primary bytes: 25,718,288
- Minimum sample: 1,332 values
- Median sample: 6,759 values
- Maximum sample: 36,684 values
- Significant digits: 6 → 2,865,842; 5 → 294,361; 4 → 29,544; 3 → 9,113;
  2 → 664; 1 → 244; zero → 15,018
- Exact +0.0 Hz values: 15,018 (0.47%) in 338 tracks, at most 1,027 in one track;
  kept verbatim
- Positive range: 61.735–3,284.25 Hz; 395 values above 1,400 Hz in 7 solo tracks,
  kept verbatim as upstream tracking outliers
- Strict v2: OK. Own best ratio 4.20 (top op `zl.delta_int`), gap +7.52%. Nearest
  `binance_spot_1m_klines_2024_q1:taker_buy_base_volume` (fdist 0.244, d_bf
  0.32, c_top3 0.66, not a clone). No redundant series, sibling clones, fill
  warnings or interleave warnings.
- Aggregate SHA-256 of samples concatenated in index order:
  `94f147ab42da1c27987912d64b44b88f67023edfe435f1c55e4b2f05ea6c89d1`

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` passes with no warnings.
- **verify.sh:** `bash staging/<id>/verify.sh` re-run by the judge. The self-test
  passes, all 360 samples are re-derived byte-for-byte from the local chunks, and
  totals, zero count and significant-digit histogram match the build stats.
  build.sh and the scripts contain no network or credential use.
- **Footer checks:** all 90 `hz` chunks carry `SizeStatistics` rep/def histograms
  and `Statistics` min/max, so the decoder's checks against them ran on every row
  group rather than being skipped.
- **Bytes (struct):**
  - Within each string the contour is smooth: median |delta| 0.02–0.24 Hz.
  - The 1st percentile of positive values per string is 82.0 / 110.2 / 147.2 /
    196.0 / 246.9 / 329.4 Hz, the open-string pitches of standard tuning. This
    confirms correct level/dictionary decoding and string order.
  - The exponent histogram covers only +0 and 32–4096 Hz.
  - No sign bits are set, and no NaN or infinite values occur.
  - Zeros are short runs, mostly inside a string's contour.
  - All 360 sample hashes are unique. The only cross-sample identical 64-value
    window is an all-zero run, so there are no near-duplicate tracks.
- **Rights:** read the downloaded LICENSE and card myself. The `annotation/`
  directory mentioned in the LICENSE is absent from the pinned tree, so the
  parquet is the only reachable form of the annotations.
- **Novelty:**
  - `novelty.py --terms` finds no registry or downstream hits.
  - `--type`/`--instrument`/`--archive` return 0 each.
  - The vocabulary and downstream family lists hold no f0 contour; the only
    downstream pitch family is symbolic `midi_note_pitch_u8`.
  - `novelty.py --url` crashes inside the tool ("Invalid IPv6 URL"), so source
    URLs were grepped in manifests and the registry instead, with no matches.
- **Shape:** per-string contours alone have median 1,460 values, so grouping by
  track (the parquet row) is not a floor workaround.
