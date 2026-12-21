# Rat hindlimb Vicon mocap: C3D marker reconstruction residuals (uint8)

Source: Hugging Face dataset
[`hudsonburke/rat-hindlimb-mocap`](https://huggingface.co/datasets/hudsonburke/rat-hindlimb-mocap),
pinned revision `48478107212aaa6f608ca19ec4d944cfed7e139a`. Licence: MIT
(dataset card front matter `license: mit`; HF API `cardData.license = mit`).

## What is collected

The dataset holds original Vicon Nexus exports of overground rat walking trials
(`sourcedata/<subject>/<session>/WalkNN.c3d`). The cameras record at 200 Hz and
four Bertec force plates are sampled at 1 kHz. Every C3D point record has
four words, `x, y, z, w`. In the C3D standard, `w` packs the
camera-contribution mask (high byte) with the **residual** (low byte): the
mean distance between the reconstructed 3D point and the camera rays that
produced it, in units of `|POINT:SCALE|`. A negative `w` marks an invalid
point.

Each sample is one trial, holding the residual byte of every point slot in
every frame. It is ordered frame-major, then by slot as stored, with shape
`[frames, POINT:USED]` and type uint8:

- value = `int(w) & 0xFF` when `w >= 0`. Steps are 0.01 mm (`POINT:SCALE = -0.01`),
  and typical values are 20-40 (0.2-0.4 mm);
- value = `255` when `w < 0` (invalid or occluded point, the C3D invalid code);
- the camera-mask byte (`int(w) >> 8`) is 0 in these exports. The scripts
  assert this and never emit it.

Marker coordinates, analog force-plate channels, videos and Vicon sidecars are
**not** emitted.

## Selection (bounded, deterministic)

`discover.sh` documents how `sources.tsv` was produced:

1. List all subjects with the HF tree API, per subject and recursive. The
   repo-level `?blobs=true` sibling list is truncated at 100,000 entries and
   misses every subject after H06.
2. Keep plain Walk trials: 8,415 files. Static, `*_cyclicfill`, `*_splinefill`
   and other oddly named files are dropped.
3. Read and parse the first 16 KiB of each file (32 KiB when the parameter
   section is longer). Every readable file is float format with
   `POINT:SCALE = -0.01` and a 200 Hz rate. One file had a corrupt header.
4. Keep **unlabelled** raw reconstructions only (all `POINT:LABELS` are `*N`),
   which leaves 5,860 trials. The 2,554 labelled/processed trials store
   residual 0 throughout.
5. Keep a single exporter: `MANUFACTURER:VERSION_LABEL = 2.12.0.131369h` with
   `SUBJECTS:MARKER_SETS = Rat_Model_Bilateral`, which leaves 5,654 trials
   (4.98 GB). Mid-trial range probes showed that the other Nexus
   versions are mostly zero-residual re-exports. All-zero counts by version:
   2.13.0 12/12, 2.10.3 6/6, 2.16.0 4/4, 2.15.0 8/12, 2.12.1 4/12, against
   8/78 for 2.12.0.
6. In each of the 705 session directories (153 subjects), rank the trials by
   `sha256(path)` and keep the first 3. This gives **1,998 files,
   1,821,733,984 bytes, and 20.5 M point-slot values** (median 7,904 per trial).

Build drops two kinds of trial, and verify re-derives the drop list on its own:

- `zero_residual_reexport`: no valid point has a residual above 0.
- `mostly_invalid`: at least 80% of the points are invalid.

The realized counts are written to
`$DATA_DIR/filtered/<id>/build_report.json` and to the manifest.

## Realized output (build of 2026-12-21)

- Of 1,998 trials, 1,899 samples are kept. 99 are dropped: 22
  `zero_residual_reexport` and 77 `mostly_invalid`.
- 18,178,498 uint8 values (= bytes). Median sample: 7,644 values. All 256
  byte values occur.
- Across all samples, 50.4% of values are the invalid code 255. The highest
  share in a single sample is 79.98%, just under the 80% drop threshold. Valid
  residuals peak at 0.29-0.34 mm, at about 1% each per step.
- 286 points have a genuine valid residual of 255 (2.55 mm). They cannot be
  told apart from the invalid code, and are counted per sample in
  `valid_255_count`.

## Extraction ratio

Each frame carries 120-240 analog float words next to 13-14 point records. As
a result, 1.82 GB of C3D yields 18.2 MB of residual bytes. The
dataset also publishes `processed/**/points.parquet`, but decoding Parquet
(compressed pages) is outside the pure-stdlib toolset. The C3D files are the
original source.

## Scripts

- `download.sh`: fetches the card (size, SHA-256 and the `license: mit` line
  are checked) and every file in `sources.tsv`. Each download is resumable
  (`curl -fL -C -`, stall-bounded) and checked for exact size and SHA-256.
  Every file then goes through a full C3D structural check
  (`scripts/c3d.py check-all`); invalid files are removed and the script fails.
- `build.sh`: runs the synthetic self-test, then `scripts/build_residuals.py`,
  which writes the samples, `index/<id>/samples.jsonl` and
  `filtered/<id>/build_report.json`.
- `verify.sh`: runs the self-test and checks the licence line, then runs
  `scripts/verify_residuals.py`. That is a separate parameter walker and
  `array('f')` decoder that does not import `c3d.py`. It re-derives every
  sample byte for byte and recomputes the drop set, every index field, the
  sample directory listing and the manifest totals. It fails on degenerate
  output.
- `scripts/selftest.py`: builds synthetic Intel float C3D files in memory
  (locked parameter records, interleaved point and analog frames). It checks
  that both decoders recover the exact residuals, and that they reject a wrong
  scale, a wrong rate, truncation, a non-zero camera mask and labelled trials.

## Caveats

- A valid residual of exactly 255 (2.55 mm) would collide with the invalid
  code. Build counts such points per sample (`valid_255_count` in the index).
- The licence is declared at repository level on the dataset card, not per
  file.
- Point slots are unlabelled reconstruction slots, so slot identity is not
  anatomically fixed across trials.
