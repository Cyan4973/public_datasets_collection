# DANDI:000013 whisker base angle (1 kHz video tracking), float64

One sample = one behavior session: the complete
`/acquisition/behavior/theta_at_base/data` series of the Svoboda lab's
DANDI:000013 dataset (Hires, Gutnisky et al., eLife 2015). Each value is the
angle in degrees of a mouse whisker at its base, relative to the mediolateral
axis, in one 1 ms frame of high-speed video. The mice were head-fixed and
localized a pole with a single whisker. The values are native little-endian
float64 and are written unchanged.

- Source: DANDI Archive dandiset 000013, published version `0.220126.2143`
  (DOI 10.48324/dandi.000013/0.220126.2143). 52 session NWB files from
  23 mice, 11.41 GB.
- License: CC-BY-4.0. The version metadata says
  `"license": ["spdx:CC-BY-4.0"]` and access is `dandi:OpenAccess`.
  `download.sh` re-checks both on every run. The citation in `manifest.toml`
  is copied verbatim from the version's `citation` field.
- Output: all 52 sessions, 28,635,546 values = 229,084,368 bytes. Sessions
  hold 95,000 to 1,510,302 frames (median 497,550).
- Download: about 486 MB, all as HTTP byte ranges of the S3 blobs. That is
  424 HDF5 metadata blocks of 64 KiB (27.8 MB), 229,084,368 bytes of
  theta_at_base data and the same amount of theta_at_base timestamps. Whole
  files are never fetched.

## Selection

Every session file of the version is kept, so there is no picking.
`sessions.tsv` pins, per session: the order (path order), asset id, path,
subject, label, date, blob id, file size, DANDI etag, sha2-256, N, and the
byte addresses of the data and timestamps datasets. The pins come from a
metadata walk of all 52 files on 2026-11-30, which fetched 8-9 blocks of
64 KiB per file. The data and timestamps addresses found by that walk equal
the LINDI reference offsets (`lindi.neurosift.org`) for all 52 files.
`check-metadata` requires the live listing to equal `sessions.tsv`.

## Decode

The parser is pure standard-library Python. `scripts/nwb_hdf5.py` is the
accepted strict HDF5 subset reader, copied unchanged (docstring edited) from
`dandi_001201_link_utah_threshold_crossings_u8`. `scripts/whisker.py` walks
`/ -> acquisition -> behavior -> theta_at_base` over cached 64 KiB blocks.
When the parser hits a block that is not cached yet, `download.sh` fetches it
with curl and runs the parser again. The walk requires:

- `behavior` with `neurodata_type == "BehavioralTimeSeries"`;
- `theta_at_base` with `neurodata_type == "TimeSeries"` and description
  exactly `(degree) the angle of the whisker base relative to medialateral
  axis of the animal`;
- `data` of shape (N,), contiguous (layout class 1), no filter pipeline,
  H5T_IEEE_F64LE, size 8 x N, unit `(degree)`, `conversion` 1.0 and no
  nonzero `offset`;
- `timestamps` of shape (N,), contiguous, unfiltered, f64, unit `seconds`.

When a file is chunked, filtered or differs in any other way, the walk stops
with an error instead of guessing. None of the 52 does.

## Missing values: tracking dropouts are kept as NaN

Frames where the tracker lost the whisker are stored upstream as NaN. The
recipe keeps them in place, as stored, so every sample stays frame-aligned
with the source timestamps. Nothing is dropped or interpolated. In the full
build all 37,805 NaN (0.13% of 28,635,546 values) have the bit pattern
`0xFFF8000000000000`. 33 of the 52 sessions have at least one NaN. The
per-session NaN share is 0 to 3.43%; the three highest are
sub-anm106213_ses-20100822 (3.43%, longest run 3,894 frames, about 0.8 of a
trial), sub-anm101105_ses-20100620 (1.66%, run 2,164) and
sub-anm226695_ses-20140224_obj-y42tpg (1.02%, run 2,595). Every other session
is below 0.3%. Inventory, build and verify all stop on:

- a NaN with any other bit pattern, or +-Inf;
- a finite angle outside +-180 degrees;
- a NaN share above 0.10, or fewer than 1000 distinct finite values;
- a duplicate sample.

Index `min`/`max` ignore NaN. `nan_count`, `nan_fraction` and `max_nan_run`
are recorded per sample. `verify_whisker.py` checks the same policy with
different code: `struct.iter_unpack`, `math.isnan`/`isinf`, a per-NaN byte
comparison and a struct float32 round trip. It then byte-compares every
sample with its source span.

## Time base and trials

The timestamps are fetched only for validation and index fields; they are not
emitted. Every session is a 1 kHz frame series: within a trial, every
step is exactly 1 ms. Over the full build (5,978 trials), every trial has
4,500, 4,501, 5,000 or 5,001 frames. The gaps between trials are 0.69 to
1,046 s; most are a few seconds, and a few long pauses occur within a
session. The NWB writer stored all trials of a session
as one TimeSeries, and that stored session series is the sample. It is not
split at trial gaps, and sessions are never joined. The checks are: steps
strictly positive, at least 99% of steps exactly 1 ms (within 1e-6 s), and
steps of 0.1 s or more counted as trial gaps. Any other step is counted as
`irregular_steps`; the full build has none in any of the 52 sessions
(5,978 trials in total). The index records
`trials`, `trial_gaps`, `frame_steps`, `irregular_steps` and the first and
last frame times.

## Homogeneity

The whole dataset comes from one lab, one behavioral paradigm (head-fixed
active pole localization with a trimmed whisker pad), one tracking pipeline,
one quantity and unit (degrees), one frame rate (1 kHz, checked in all 52
sessions) and one NWB writer. Sessions differ in animal,
date and in the set of other modalities recorded (the `+ogen` files from 2013
and 2014 also hold optogenetic stimulation). Those other modalities are not
read. The whisker angle is the same measurement in all of them. Excluded
series: `theta_filt`, the Hilbert products (`set_point`, `amplitude`,
`phase`), `delta_kappa`, `distance_to_pole`, the boolean touch, lick and pole
flags, `CurrentClampSeries` and `SpikeTrain`.

## Width honesty

In the full build, 0 of the 28.6 M finite values are float32-exact, and nearly every value is distinct (for example, 746,671
distinct values in 747,166 frames). The source stores no coarser lattice, so
float64 is the native width. Index field `float32_exact_values` records this
per sample.

## Novelty (honest ranking)

This is a new quantity in a known modality: behavioral kinematics from video
tracking. `novelty.py --url https://dandiarchive.org/dandiset/000013 --terms
whisker theta_at_base vibrissa` finds no recipe, registry or downstream
match. The only hits are the other DANDI recipes on the same host, which hold
electrophysiology and imaging, not behavior. The nearest local kinematics
families are `gazebase_eyelink1000_gaze_position_f64` (eye gaze),
`figshare_fukuchi_marker_trajectories_f32` (mocap) and
`comma2k19_global_pose_ecef_positions_f64`. None holds rodent vibrissa
kinematics. The binding test is `zlsim.py gate` after the build. A
pre-download probe on 2026-11-30 ran that gate on the 8 complete probed
sessions (3.6 M values) and rated them OK, not redundant. The nearest
family was `noaa_stofs2d_glo_adcirc_station_water_level_f64` at feature
distance 0.066 with compression loss 0.042; both are outside the redundancy
thresholds of 0.05 and 0.03. The next nearest were GWOSC strain (0.102) and
rMD17 trajectories (0.107). The own compression ratio is only about 1.28,
consistent with full-mantissa doubles.

## Files

- `download.sh` runs the self-test, then the license, listing and asset
  checks, then the metadata rounds, then the data and timestamps spans, then
  `inventory` (value policy, timestamp checks, span SHA-256s).
- `build.sh` runs the self-test, then `check-metadata` and `meta-plan` from
  the cache, then `build`. `build` writes the samples,
  `index/.../samples.jsonl` and `filtered/.../ingest_stats.json`.
- `verify.sh` runs the self-test and then `verify_whisker.py`. That script
  does its own HDF5 walk, re-applies the value and timestamp policy,
  byte-compares the samples, recomputes every index field and checks the
  file set and the manifest counts.
- `scripts/selftest.py` builds a synthetic DANDI:000013-like HDF5 file byte
  by byte, with a decoy `theta_filt` sibling. Both decode paths must
  reproduce it exactly, and 18 corrupted variants must be rejected.
