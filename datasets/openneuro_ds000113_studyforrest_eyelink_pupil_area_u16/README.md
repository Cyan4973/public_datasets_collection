# studyforrest (OpenNeuro ds000113): in-scanner EyeLink pupil area, uint16

Uncalibrated **pupil area** that an SR Research EyeLink 1000 reported for every
1 ms sample while participants watched the 2-hour movie "Forrest Gump" in a 3T
MRI scanner (studyforrest extension; Hanke et al. 2016, *Sci Data* 3:160092).
One sample is one complete movie-segment run (about 15 min, roughly
0.9-1.1 M values), stored as little-endian `uint16`.

## Source

- OpenNeuro ds000113, snapshot 1.3.0, public anonymous S3 bucket
  `s3.amazonaws.com/openneuro.org`.
- Files: `sub-XX/ses-movie/func/sub-XX_ses-movie_task-movie_run-N_recording-eyegaze_physio.tsv.gz`.
  That is 15 participants (sub-01..06, 09, 10, 14..20) x 8 runs = 120 files,
  543,933,794 bytes. Each one is pinned by key, size and S3 ETag (single-part, so
  ETag = MD5) in `runs.tsv`. `scripts/discover.py` documents how `runs.tsv` was
  generated from the paginated ListObjectsV2 output (4,406 `ds000113/sub-` keys,
  5 pages).
- Format: gzip TSV without a header row, 1000 rows per second, columns
  `x, y, pupil_dil, movieframe_idx`. The column names and the 1000 Hz rate come
  from the root BIDS sidecar `recording-eyegaze_physio.json`. Example row:
  `786.0\t501.8\t1246.0\t1`. During blinks and tracking loss, x and y are blank
  and the pupil value is `0.0`.
- Quantity: the data paper describes column 3 as "a pupil area measurement".
  It also says the pupil area "was not calibrated, hence the actual physical
  pupil area cannot be computed". Units are therefore EyeLink arbitrary
  pupil-size (area) units.
- Instrument: an EyeLink 1000 with an MR-compatible telephoto lens and
  illumination kit. The camera sits just outside the bore, about 100 cm from the
  participant's left eye. Monocular tracking at 1000 Hz.

## License

ODC Public Domain Dedication and License (PDDL-1.0).

- studyforrest.org/access.html: "All data are released to the public under the
  ODC Public Domain Dedication and Licence (PDDL)."
- The data paper says the same ("All data are made available under the terms of
  the Public Domain Dedication and License (PDDL; ...)").
- The snapshot's `dataset_description.json` has no `License` field. OpenNeuro
  publishes public datasets under CC0.

## Scope and exclusions

- Included: all 120 in-scanner (ses-movie) eyegaze runs are downloaded and
  decoded.
- Excluded: the 120 in-lab `sub-*/beh/` eyegaze recordings. They come from a
  desktop-mount EyeLink with different optics, distance and lighting, so the
  pupil-area scale differs. They are never fetched, to keep the family to a
  single regime.
- Not emitted: gaze x/y (0.1 px decimal text), `movieframe_idx`, and every other
  ds000113 modality.
- Tracking failures: runs where the 0 loss code makes up 80% or more of the
  samples are excluded. In the realized build that is 6 runs, all from sub-05
  (runs 1, 2, 3, 5, 6, 7 at 0.87, 0.87, 0.82, 0.85, 0.90, 0.94). The excluded
  runs and their zero fractions are listed in `filtered/<id>/ingest_stats.json`.
- Realized output: 114 of 120 runs, 102,411,041 values, 204,822,082 bytes,
  overall zero fraction 0.112. Near the limit and kept: sub-05 runs 4 and 8
  (0.781, 0.799). sub-20 runs sit at 0.24-0.57 zeros.

## Conversion

- Parse each row's third field as an exact integer: fast path `NNNN.0`,
  otherwise `float()` plus an integrality check.
- Blank, NaN, Inf, fractional, negative and >65535 values are fatal. Nothing is
  rounded.
- 0 (loss or blink) is kept in place. Each sample records its zero count and
  zero fraction in the index.
- The column is written in row order as `<u2` to
  `samples/<id>/eyelink_pupil_area_u16/<sub>_ses-movie_task-movie_run-<N>_pupil_area.bin`.

## Scripts

- `download.sh`:
  - runs the synthetic self-test
  - fetches and checks the BIDS metadata
  - fetches the license page (best effort)
  - lists the bucket with continuation-token pagination and requires the live
    ses-movie eyegaze set to equal `runs.tsv` (key, size, ETag)
  - fetches each run with `curl -C -` and stall-based limits into `.part`
  - checks size, MD5 = ETag, the full gzip stream, 4 fields per row and the
    integer pupil range
  - writes `download_inventory.json` with SHA-256 checksums
- `build.sh`: works from local files only. It re-checks the checksums, decodes
  every run, applies the 80% zero rule, and writes the samples, the index and
  `ingest_stats.json`.
- `verify.sh`: an independent streaming re-parse (zlib `decompressobj` and
  `float()`). It byte-compares every sample, re-derives the kept/excluded split,
  checks index fields, manifest counts, floors and the 1 GB cap, and rejects
  constant or degenerate traces.

Logs are written to `$DATA_DIR/logs/<id>/`.

## Novelty (nearest existing families)

- `gazebase_eyelink1000_gaze_position_f64`: the same tracker model at 1 kHz,
  but it emits gaze angle (x/y degrees) as float64 from a different archive.
  GazeBase pupil area was explicitly not emitted.
- `dandi_000678_mouse_pupil_diameter_f64`: mouse pupil diameter fitted from
  video, as a float64 pixel length.
- No 16-bit eye-tracking or pupillometry family exists locally, and no
  ds000113 recipe exists.
- Strict v2 (`tools/autocollect/strict_v2.py gate`, run at build time): verdict
  STRONG, not redundant, no fill or interleave warnings. best_bf 4.82 (top op
  `zl.sparse_num`), production gap -6.7%. The nearest family is the HRRR CAPE
  u16 codes (fdist 0.41, d_bf 0.10), then SRTM elevation (0.44); MIT-BIH ECG is
  at 0.55. All are far above the 0.15 clone threshold. The sampled mode share is
  0.30 (the 0 loss code, weighted by the high-loss sub-20/sub-05 runs).

## Caveats

- The pupil area depends on camera geometry and gaze angle (the tracker is
  uncalibrated), so absolute levels differ between participants. The scale and
  lattice are the same for every run: integer area units from one instrument
  and one setup.
- At 1 kHz the trace is smooth and oversampled, with mostly small deltas and
  0-runs at blinks.
