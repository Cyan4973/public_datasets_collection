# DANDI:000485 + 000888 larval zebrafish heading (250 Hz video tracking), float64

One sample is one free-swimming session: the complete
`/processing/Recorded behavior data/Heading/Fish heading/data` series of one
NWB file from the Haesemeyer lab's thermal-plaid experiments. Each value is the
absolute body heading of a single larval zebrafish, in radians, for one frame
of the 250 Hz overhead tracking camera. The fish swims freely in an arena with
a spatial temperature pattern (the "plaid"). The values are native
little-endian float64. They are inflated from the deflate chunks and written
unchanged.

- Source: DANDI Archive, published versions `0.241014.2127` of
  - DANDI:000485 "Thermal Plaid Experiments" (shallow gradients), 37 sessions,
    1.30 GB, DOI 10.48324/dandi.000485/0.241014.2127;
  - DANDI:000888 "Thermal Plaid Experiments - steep gradients", 52 sessions,
    1.83 GB, DOI 10.48324/dandi.000888/0.241014.2127.
- License: CC-BY-4.0. The metadata of both versions says
  `"license": ["spdx:CC-BY-4.0"]` and access is `dandi:OpenAccess`.
  `download.sh` re-checks both on every run. The two citations in
  `manifest.toml` are copied verbatim from the versions' `citation` fields.
- Output (planned from the 2026-12-21 metadata walk): all 89 sessions,
  66,788,312 values = 534,306,496 bytes. Sessions hold 750,042 to 751,292
  frames, about 50 minutes each.
- Download: about 262 MB, all as HTTP byte ranges of the S3 blobs. That is
  2,343 HDF5 metadata blocks of 4 KiB (9.6 MB) plus 244 chunk runs
  (252.6 MB: 94.6 MB of heading chunks, 155.7 MB of timestamp chunks, plus
  B-tree nodes between them). Whole files (3.13 GB) are never fetched.

## Selection

Every session file of both versions is kept, so nothing is picked.
`sessions.tsv` pins, per session: order (dandiset, then path), dandiset,
asset id, path, subject, session label, sample name, session start, blob id,
file size, DANDI etag, sha2-256, N, chunk rows C, and the chunk B-tree
addresses and stored chunk byte totals of data and timestamps. The pins come
from a metadata walk of all 89 files on 2026-12-21, which took 23-31 blocks of
4 KiB per file. `check-metadata` requires the live listings to equal
`sessions.tsv`.

Asset paths in 000888 contain `#` (e.g. `sub-la-plaid-01-0119-nac-het-#2024-1-25/...`).
The recipe never builds a URL from a path. It uses the unsigned public S3 blob
URL that each asset lists in its own `contentUrl`
(`https://dandiarchive.s3.amazonaws.com/blobs/<b[0:3]>/<b[3:6]>/<blob>`). Every
206 response must carry the pinned total size and ETag, which equals the DANDI
etag. Sample file names replace characters outside `[A-Za-z0-9._-]` with `_`
and add the prefix `dandi<id>_`.

## Decode

The parser is pure standard-library Python. `scripts/nwb_hdf5.py` is the
accepted strict HDF5 subset reader. Its code is unchanged; only the docstring
was edited. It was copied from `dandi_000678_mouse_pupil_diameter_f64`. This
recipe uses its chunked path (v1 raw-data chunk B-tree, `inflate_exact`).
`scripts/heading.py` walks `/ -> processing -> Recorded behavior data -> Heading -> Fish heading`
over cached 4 KiB blocks. When the walk hits a block that is not cached yet,
`download.sh` fetches it with curl and runs the walk again. The walk requires:

- `Heading` with `neurodata_type == "CompassDirection"`;
- `Fish heading` with `neurodata_type == "SpatialSeries"`, namespace `core`, and
  description exactly `Absolute fish heading in radians.`;
- `data` of shape (N, 1), H5T_IEEE_F64LE, chunked (C, 1), and exactly one
  filter, deflate level 4. Its unit must be `radians`, `conversion` 1.0, and
  there must be no offset;
- `timestamps` of shape (N,), f64, chunked (C,), deflate 4, unit `seconds`;
- a complete chunk grid: every chunk present once, filter mask 0, no overlaps,
  all inside the file.

C is chosen per file by the HDF5 writer (2930-2935 rows). There are always
256 chunks. Chunks whose byte gaps are at most 64 KiB are fetched as one run.
In 000888 the heading chunks are split into 2-3 runs. Each chunk is inflated
to exactly 8 x C bytes, and the chunks are joined in element order. The last
chunk is stored full-size, so only its first N mod C rows are kept. The
plan for one cross-checked 000888 session matched the LINDI reference index
(`lindi.neurosift.org`) for all 512 data and timestamps chunks, both address
and size. A heading vector decoded this way matched an independent probe
decode byte for byte in 8 sessions (4 per dandiset).

## Missing values: tracking gaps are kept as NaN

Frames without a tracked fish are stored upstream as NaN. The only bit
pattern is `0x7FF8000000000000`. The recipe keeps them in place, as stored,
so every sample stays frame-aligned with the source timestamps. Nothing is
dropped, trimmed or interpolated. Every session starts with a NaN run
of 30,002-31,871 frames (about 120 s before tracking starts), followed by
short dropouts. Over all 89 sessions the NaN share is 4.1-25.9% (000888 runs
higher; two sessions exceed 0.2, the maximum is 0.2592). That is
much more than the card's "rare NaN" estimate, which came from mid-session
windows only. Inventory, build and verify all stop on:

- a NaN with any other bit pattern, or +-Inf;
- a finite heading outside [0, 2*pi);
- a NaN share above 0.50 (raised from 0.25 after the full inventory), or fewer than 1000 distinct finite values;
- a duplicate sample.

Index `min`/`max` ignore NaN. `nan_count`, `nan_fraction`, `leading_nan_run`
and `max_nan_run` are recorded per sample. `verify_heading.py` checks the same
policy with different code (`struct`, `math.isnan`, a per-NaN byte
comparison).

## Time base

The timestamps are fetched only for validation and index fields; they are
not emitted. In the probed sessions they start at 0.0 and step by exactly
4 ms (250 Hz, |step - 0.004| < 1e-9), with no irregular steps and about
3,002 s per session. The policy is: steps strictly positive, at least 99%
within 1e-6 s of 0.004 s, and no step above 1 s. The index records the first
and last time, the median and maximum step, and `irregular_steps`.

## Homogeneity

One lab, one free-swimming thermal-plaid rig and tracker, one quantity and
unit (absolute heading, radians, reference frame `Down`), one frame rate, and
one NWB layout. All 89 files have the same group path, dtype, filter, attrs
and 256-chunk grid. The two dandisets differ only in the temperature
gradient's steepness, i.e. the stimulus, not the measurement. The probed
sessions of both dandisets fall in one band: about 53-67% repeated
consecutive values, 21k-37k distinct values per session, and xz ratio
8.5-13x (000485 10.5-13.0, 000888 8.5-10.1). Excluded, all left out
deliberately:

- `Position/Chamber position`: interleaved x, y in mm on a 1/8 mm lattice,
  so it is f32-exact;
- `Cumulative tail angle`: a different quantity;
- the `Experimental information` module;
- the replay controls DANDI:000486/000889: same rig but a stimulus-replay
  paradigm; left out by default to keep one regime;
- the two-lane Haesemeyer sets (000697-000708, 001426, 002025-002027): a
  different rig, two fish per file, 180k-frame lanes.

## Width honesty

Larval zebrafish swim in discrete bouts, so the heading is held between
bouts. Many held values are angles of small integer pixel vectors. In one
chunk the top modes were 0.0, atan(1/19) and 7*pi/4, and other frequent
values are atan(1/2), pi/4, pi/2 and pi - atan(2). No integer code is stored,
though, and the values are transcendental doubles. In the probed sessions,
the only float32-exact finite value is exactly 0.0 (0.20-1.05% of finite
frames). Float64 is the stored and only lossless width. A judge may still
consider the stream low-entropy: it holds 21k-37k distinct values per
~720k finite frames, and about 60% of frames repeat the previous value.
Index fields `float32_exact_values`, `zero_count`, `distinct_finite_values`
and `repeated_consecutive_values` record this per sample.

## Novelty (honest ranking)

This is a new quantity in a known modality: behavioral kinematics from video
tracking. `novelty.py --terms zebrafish` matches only
`dandi_001076_zebrafish_calcium_fluorescence_f32` (calcium imaging). The
registry has no entry for 000485, 000888, haesemeyer or fish heading.
`novelty.py --url` was not usable: per the card, it crashes on any URL. The
nearest local kinematics families are `dandi_000013_whisker_base_angle_f64`
(a continuous, full-mantissa mouse whisker angle) and the IBL wheel and
fly-kinematics recipes. A pre-download Strict v2 gate
(`tools/autocollect/zlsim.py gate`) ran on 8 probe sessions (4 per dandiset,
6.0 M values) and rated them **OK**, with no clone. The nearest family was
`cdaweb_reach_iridium_dosimeter_dose_rate_f64` (flavor x) at fdist 0.284
(d_bf 0.68). Flavor w had fdist 0.287 but c_top3 0.046 and d_bf 0.045, which
fails the fdist < 0.15 condition, so it is not a clone. The own best ratio
was 10.2, and the production gap was -4.35%. The binding test is the gate
on the full build.

Full-build result (2026-12-21, all 89 samples): verdict **OK**, no
redundant series, no sibling clones, no fill or interleave warning. Own
best ratio 9.76 (top op `zl.tokenize_numeric_sorted`), production geomean
9.21 (gap -7.72%). The nearest family is again
`cdaweb_reach_iridium_dosimeter_dose_rate_f64` flavor x at fdist 0.288
(d_bf 0.63, not a clone). Flavor w has fdist 0.297 and d_bf 0.088, and
`tr_train:clickbench_funiqid` has fdist 0.312 and d_bf 0.069. Both are
compression-close, but neither meets the feature-distance condition.

`tools/autocollect/gate.py` passes with one warning: "52% of scanned
values are NaN". The cause is how the gate samples. It reads about 22.5k
values from the start of each of the 89 files, and every session begins
with a 30,002-31,871-frame NaN pre-tracking run. Over the whole output the
NaN share is 4,925,010 / 66,788,312 = 7.4%.

## Files

- `download.sh` runs the self-test, then the license and listing checks for
  both dandisets, then the metadata rounds, then the chunk runs, then
  `inventory`. `inventory` inflates everything, applies the value and clock
  policy, and records the SHA-256 of every run and decoded vector.
- `build.sh` runs the self-test, then `check-metadata` and `meta-plan` from
  the cache, then `build`. `build` writes the samples,
  `index/.../samples.jsonl` and `filtered/.../ingest_stats.json`.
- `verify.sh` runs the self-test and then `verify_heading.py`. That script
  does its own walk, finds every chunk inside the run files by name,
  re-inflates with `zlib.decompress`, re-applies the policy, byte-compares
  the samples, recomputes every index field, and checks the file set, the
  ingest stats and the manifest counts.
- `scripts/selftest.py` builds a synthetic plaid-like HDF5 file byte by byte.
  The file has a two-level chunk B-tree, an edge chunk, a >64 KiB gap (two
  runs), a leading NaN run and a decoy `Chamber position`. Both decode paths
  must reproduce it exactly, and 21 corrupted variants must be rejected by
  both.
- `sessions.tsv` holds the 89 per-session pins.
