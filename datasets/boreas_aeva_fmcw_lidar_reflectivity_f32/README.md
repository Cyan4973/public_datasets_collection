# Boreas Road Trip Aeva Aeries II FMCW lidar per-point reflectivity (float32)

Per-point calibrated **reflectivity** from the roof-mounted Aeva Aeries II
frequency-modulated continuous-wave (coherent, "4-D") lidar of the UTIAS ASRL
Boreas test vehicle (Toronto). This is the Boreas Road Trip (Boreas-RT)
release, December 2024 campaign. One sample is one complete published Aeva
frame file (`<sequence>/aeva/<timestamp_us>.bin`), reduced to its native
float32 reflectivity array in point order.

## Source and license

- Bucket: `s3://boreas`, read anonymously over HTTPS at
  `https://boreas.s3.amazonaws.com/` (AWS Open Data Registry, not
  requester-pays).
- License: CC BY 4.0. pyboreas `DATA_LICENSE.md`: "The Boreas and Boreas Road
  Trip datasets are licensed under a Creative Commons Attribution 4.0
  International Public License ("CC BY 4.0")." The pyboreas README says
  Boreas-RT "additionally includes an Aeries II FMCW lidar", i.e. these
  `aeva/` frames. The AWS registry entry also lists CC BY 4.0. `download.sh`
  aborts if the license sentence changes.
- Field order: pyboreas `utils.load_lidar` docstring: "Can also be used to
  load an Aeva lidar pointcloud using dim=10 ... [x, y, z, radial velocity,
  intensity, signal quality, reflectivity, time, point_flags] (where
  pointflags is a float64, so counts as two fields ...)". Each point is
  therefore 40 bytes: eight little-endian float32 fields followed by an
  8-byte flags word. Reflectivity is float field 6 (0-based), at byte offset
  24. `download.sh` keeps a copy of `utils.py` and aborts if that docstring
  changes. pyboreas `DATA_REFERENCE.md` still has an outdated 7-field Aeva
  comment (`[x, y, z, intensity, Doppler, laser_number, time]`). It does not
  match these files: every one of the 178,387 listed December 2024 frame
  sizes is a multiple of 40, and the probed values only make sense under the
  10-slot layout.

## Selection

`discover.sh` documents the resolution and re-derives `sources.tsv`:

- Keep the 29 top-level prefixes matching `boreas-2024-12-DD-HH-MM`. This
  excludes `boreas-2024-12-05-13-36-aeva-lidar-calib` (a calibration run),
  the 2022-08 sequences (their `aeva_without_intensity/` uses a different
  layout) and the 2025 campaigns (kept out so the family stays one campaign).
- List each `aeva/` prefix with ListObjectsV2, following continuation tokens:
  178,387 frames, 1,694 to 11,240 per sequence.
- Sort by timestamp and take indices `floor((2k+1) n / 12)`, k = 0..5, so 6
  evenly spaced frames per sequence: 174 frames, 499,031,640 bytes.
- All selected objects are single-part uploads, so the ETag is the MD5.
  `sources.tsv` pins key, size, MD5 and point count.

## Conversion and policy

- Read each file as `N = size / 40` points. Copy the 4 bytes at offset 24 of
  every point bit-for-bit, in point order, into
  `samples/<id>/boreas_aeva_frame_reflectivity_f32/<sequence>__<timestamp_us>.f32`.
- Missing values: Aeva frame files hold detections only, with no padding
  records and no sentinel. The following are fatal in download, build and
  verify alike, because they would signal a layout change or corruption:
  - a NaN or infinite value in any of the eight float32 fields
  - negative reflectivity
  - |x|, |y| or |z| > 1000 m
  - |radial_velocity| > 300 m/s
  - time outside [0, 1e9]
  - fewer than 10,000 points, or a size that is not a multiple of 40

  Nothing is clamped or dropped. A reflectivity of 0 would be kept (none was
  seen in probes) and is reported per sample as `zero_fraction`.
- Index min/max are computed from the stored float32 values.
- `verify.sh` does not import the build code. It decodes every point again
  with `struct.iter_unpack('<8f8x')` and compares sample bytes exactly. It
  rejects samples with fewer than 100 distinct values or a mode above 50%,
  and checks the 29 x 6 scope, index fields, SHA-256 values and manifest
  totals.

## Excluded fields

These fields were checked in probes and are excluded:

- x/y/z: geometry, which other lidar families already cover.
- radial_velocity: on a 1/256 m/s lattice, with only a few hundred distinct
  values per frame.
- intensity and signal_quality: about 60-120 distinct values per frame.
- time and point_flags: bookkeeping.

## Expected output

The figures below come from the pinned sizes:

- 174 samples, 12,475,791 float32 values, 49,903,164 bytes.
- Points per frame range from 12,511 to 123,266 (median about 76,000).

Probe observations, from range GETs of 10,000-point windows in 14 frames:

- Reflectivity is typically 0.1 to 150 on diffuse surfaces, with a heavy
  retroreflector tail: maxima from about 60 up to 1.99e5 per window, and up
  to 3% of points above 100.
- No zeros, NaN or negative values were seen.
- Values are nearly all distinct (about 6,000 distinct values per 10,000
  points). Exponents span roughly 2^-3 to 2^17, so the upper bytes are used.

Realized build (all 174 frames, 12,475,791 values):

- min 0.0796, median 12.9, p90 36.8, p99 about 7.0e3, p99.9 about 7.3e4,
  p99.999 about 2.2e5; no zeros, NaN or negative values.
- 205,369 values (1.6%) exceed 1e3. 98 of 174 frames peak above 1e5.
- 42 values (in 4 frames) exceed 1e6, and 21 exceed 1e7. The overall max is
  1.25e8, in `boreas-2024-12-23-16-44__1734990376000247`. The policy does not
  clip, so these sensor-reported outliers are kept bit-for-bit.
- 1,739,105 distinct float32 values in total.

## Caveats

- The extraction ratio is about 10% (4 of 40 bytes per point). The absolute
  kept signal is about 50 MB, and no leaner public source of FMCW-lidar
  reflectivity is known.
- Scope: 6 frames per sequence, as the screener specified. That gives about
  50 MB, below the ~100 MB per-family guideline. The same rule with 12 frames
  per sequence would give about 100 MB (1.0 GB download).
- Scenes are winter drives over five days. Snow and wet roads may shift the
  distribution between sequences, but there is one sensor, one export
  layout and one campaign.
