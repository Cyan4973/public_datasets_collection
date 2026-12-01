# DANDI:001851 free-flight Drosophila wing and body kinematics (float64)

Per-trial 3-D wing and body Euler angles of freely flying fruit flies, from
the Cohen lab (Cornell) study "A multi-muscular, redundant strategy for
free-flight roll stability" (Ludlow, Whitehead, Teoh, Cohen). Each trial was
filmed by three orthogonal high-speed cameras at 8000 fps. The lab's hull
reconstruction gives, for every frame, three Euler angles per wing (stroke,
deviation, pitch) and the body's roll, pitch and yaw in the lab frame, all in
degrees. Source: the published, immutable DANDI version
[0.260521.0237](https://dandiarchive.org/dandiset/001851/0.260521.0237),
license CC-BY-4.0.

## Output

Two primary float64 series, with one sample per unique trial in each (797 trials
from 866 NWB files; see "Upstream duplicates" below):

| series | layout | values per 401-frame trial |
| --- | --- | --- |
| `wing_angles_deg_f64` | channel-major `[6, N]`: LeftWingStroke, LeftWingDeviation, LeftWingPitch, RightWingStroke, RightWingDeviation, RightWingPitch | 2406 |
| `body_orientation_deg_f64` | channel-major `[3, N]`: BodyRoll, BodyPitch, BodyYaw | 1203 |

- Each channel's N frames are contiguous, and the order above is fixed for
  every file.
- The bytes are the stored `H5T_IEEE_F64LE` values after HDF5 deflate
  inflation, with nothing changed: no rounding, re-signing, unwrapping or gap
  filling.
- The wing series are near-periodic wingbeats at about 220 Hz, roughly 36
  frames per cycle. The body series are slow trajectories. They are kept as
  two separate series because their dynamics and reference frames differ.
- 730 of the 797 trials have 401 frames (-10 to +40 ms around the
  perturbation). The other 67 are shorter and spread over 55 lengths from 33
  to 399 frames (one trial each at 33 and 79 frames, most of them over 300).
  The median is 401. The build writes the full distribution to
  `filtered/<id>/ingest_stats.json`.
- The shared timestamps (exact 1/8000 s grid) are used for validation and
  index fields only. The OptogeneticSeries (a constant laser power) is
  excluded.

The index rows carry `shape`, `channel_order`, `frames`, `t_first_s`,
`t_last_s`, `min`, `max`, `nan_count`, `nan_fraction`,
`float32_exact_values`, `sha256`, the source asset id, path and sha2-256, and
the driver line and effector parsed from the file name.

## Missing values and exclusions

- NaN values are kept in place and counted. None occur in any of the 866
  files, and no trial is excluded.
- A trial is dropped from both series if:
  - it has fewer than 16 frames;
  - any of its 9 channels is more than 50% NaN;
  - any channel has fewer than 3 distinct finite values.
- These fatal errors stop the run, and `inventory`, `build` and `verify` all
  apply them:
  - ±Inf, or a finite angle beyond ±720° (some source angles are stored unwrapped: the full 866-trial survey spans −372.5° to +401.9°, with 11 of the 7,794 channel traces exceeding ±360°);
  - any structural deviation (unexpected group members, description, unit,
    conversion/offset, dtype or filter);
  - timestamps that are not identical across a trial's channels, or a step
    other than 1/8000 s;
  - a duplicate sample, unless it is a whole-trial upstream duplicate as
    described below.

## Upstream duplicates

- Version 0.260521.0237 publishes 69 trials twice. Each pair sits in the same
  `sub-fly-<date>-<NNN>/` folder under two driver-line labels and has
  byte-identical wing and body SpatialSeries:
  - SS010162 and SS37246 for 47 CsChrimson trials of 25-07-2018;
  - SS37246 and SS41039 for 21 GtACR1 trials;
  - SS37246 and SS98650 for 1 trial.
- `build` and `verify` keep the first file in path order and skip the later
  one.
  - Skipped files are listed in `ingest_stats.json`
    (`skipped_upstream_duplicates`), and each kept row lists its twin in
    `duplicate_source_paths`.
  - A duplicate of only one series, or a duplicate across subject folders, is
    fatal.
- 866 − 69 = 797, the number of companion `.mp4` videos. 795 kept trials have
  their video. In the other 2 pairs the video is filed under the skipped
  label, so the `driver_line` index label is ambiguous for these trials. The
  emitted bytes do not depend on which twin is kept.

## Scripts

- `discover.sh` documents how `assets.tsv` was resolved; it was run once on
  2026-11-30 and only fetches JSON metadata. It reads both listing pages
  (1663 assets) and the per-asset metadata of the 866 `.nwb` assets (for
  sha2-256 and dandi-etag), and checks asset identity, `application/x-nwb`,
  OpenAccess, the S3 `contentUrl` and the species.
- `download.sh`:
  - runs the self-test;
  - re-fetches the version record and the two listing pages, then checks the
    license, access, citation and the exact 866-asset identity against
    `assets.tsv`;
  - downloads only the 866 NWB files (268,161,831 bytes; the 797 `.mp4`
    videos, about 34.5 GB, are never fetched). It uses resumable curl through
    the asset download API (`-L`, which follows the redirect to a signed S3
    URL), falling back to the public S3 blob;
  - checks each file's size, sha2-256 and HDF5 signature;
  - finally decodes every file (`fly.py inventory`).
- `build.sh` works from local files only. It runs the self-test, re-checks
  the metadata, then emits the samples, the index and `ingest_stats.json`.
- `verify.sh` re-derives every sample without `fly.py`'s decode or policy
  code. It does its own datatype, filter and chunk-grid checks, plain
  `zlib.decompress`, and IEEE bit-pattern NaN/Inf classification. It then
  re-applies the exclusion rule, byte-compares each sample and recomputes the
  index statistics, the manifest totals and the sample-directory contents.
- `scripts/selftest.py` writes a synthetic NWB-shaped HDF5 file byte by byte:
  9 chunked deflate SpatialSeries, a two-chunk channel, a continuation block
  and a decoy OptogeneticSeries. It checks the exact round trip, agreement
  between `fly.py` and `verify_fly.py` on the NaN and short-trial rules, and
  rejection of 13 corrupted variants.
- HDF5 parsing imports the accepted reader
  `datasets/dandi_000013_whisker_base_angle_f64/scripts/nwb_hdf5.py`
  unchanged.

## Probe facts (2026-11-30)

- Real files use superblock v0 and v1 object headers. Each SpatialSeries
  `data` and `timestamps` dataset is a single deflate chunk (level 4, no
  shuffle) of N float64 values.
- The series sit under `/acquisition/WingAngles` and
  `/acquisition/BodyOrientation` (not under `processing/`).
- In five probed files, every value is distinct and none is float32-exact.
- Nearest local family: `dandi_000013_whisker_base_angle_f64` (1 kHz mouse
  whisker base angle, one long 1-D series per session). This recipe differs in
  organism, rig, frame rate (8 kHz), cycle length (about 36 frames), record
  length (short trials) and multi-channel layout. The build-time `zlsim` gate
  decides whether the bytes are distinct.
