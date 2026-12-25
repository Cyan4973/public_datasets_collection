# TUM VI imu-static: motionless MEMS IMU, gyro X rate and accel Z specific force (float64)

The TUM VI visual-inertial benchmark (TUM CVG, CC BY 4.0) publishes one
calibration recording without cameras, **imu-static**. The rig's MEMS IMU (a
Bosch BMI160 according to the TUM VI paper) stood still for **111 hours** and
logged at 200 Hz, so the noise density and bias random walk could be estimated
from Allan plots. The dataset page describes it:

> imu-static: IMU data only, to estimate noise and random walk parameters of
> the IMU. The setup is standing still for 111 hours. For numpy format every
> row contains: timestamp, gyro_x, gyro_y, gyro_z, accel_x, accel_y, accel_z,
> temperature.

This recipe collects two single-component float64 series from the leading
15,000,000 rows (about 20.9 h) of the only published copy,
`dataset-calib-imu-static2.npy`:

| series | role | column | unit | lattice |
|---|---|---|---|---|
| `gyro_x` | primary | 1 | rad/s | k × radians(500/32768) = k × 2.66316e-4 (BMI160 ±500 °/s int16) |
| `accel_z` | primary | 6 | m/s² | k × 9.81/8192 = k × 1.19751e-3 (BMI160 ±4 g int16, k ≈ 8,650–8,830) |
| `timestamp` | auxiliary | 0 | s | about 5.016 ms steps |

- License: "All data in the Visual Inertial Dataset is licensed under a Creative
  Commons 4.0 Attribution License (CC BY 4.0) and the accompanying source code
  is licensed under a BSD-2-Clause License." (dataset page, section
  "License"). Cite Schubert et al., *The TUM VI Benchmark for Evaluating
  Visual-Inertial Odometry*, IROS 2018.
- Realized output: 1 sample per series, 15,000,000 values each. Primary
  output is 240,000,000 bytes (2 × 120 MB), plus 120 MB of auxiliary
  timestamps.

## Source and download

`https://cdn3.vision.in.tum.de/tumvi/imu_static/dataset-calib-imu-static2.npy`
redirects (302) to cdn2 and returns 200 with `accept-ranges: bytes`. Its
content-length is 5,117,720,464 = 80 + 79,964,381 × 64, and it was last
modified on 2018-04-03. The header is exactly
`{'descr': '<f8', 'fortran_order': False, 'shape': (79964381, 8), }` (NPY
v1.0, 80 bytes in total).

`download.sh`:

1. Checks the published `.md5` (`a1c62269c620a77b7c4b902887a26f54`, which
   covers the full file only) and the HEAD size as version pins.
2. Fetches bytes `0-960000079` (header + 15,000,000 rows) with an open-ended
   resumable range loop. Each piece must be HTTP 206 and is appended to a
   `.part`. Stalls are bounded with `--speed-limit 1024 --speed-time 120`,
   with no `--max-time`, and re-runs resume.
3. Runs `scripts/check_prefix.py`, which checks:
   - the exact size, and the exact header bytes;
   - the sha256 of six windows (64 KiB at offsets 0, 240000080, 480000080,
     720000080 and 959934544, plus 8 MB at 384000080), pinned from
     author-phase range GETs;
   - the full-prefix sha256
     `82cabcdf0b8ccce59e46d90eec05791618034c369388d48de5f26cd2c2b222dc`,
     pinned in `scripts/imu_common.py` from the first download
     (2026-12-25). The digest is printed on every run.
   - a semantic scan: all 8 columns finite, timestamps strictly increasing,
     and gyro_x and accel_z on their lattices.

Download size: 960,000,080 bytes, plus a few small metadata requests.

## Conversion

`build.py` reads whole-row chunks into `array('d')` (byteswapped on big-endian
hosts) and slices `[1::8]` (gyro_x), `[6::8]` (accel_z) and `[0::8]`
(timestamp). It writes each slice as little-endian float64. The output bytes
are the source bytes: nothing is rebuilt from k × step, rounded, calibrated or
reordered. Before writing, every gyro and accel value must be finite and within
1e-9 of an integer multiple of its step with |k| ≤ 32768, and every timestamp
must be finite and increasing. Any failure is fatal. Nothing is filled or
dropped.

`verify.py` re-decodes independently with `struct.iter_unpack('<8d')` and
requires byte identity with each sample. It re-tests the lattice with
independently written step constants. It also checks the index exactly
(sha256, sizes, counts, stored-dtype min/max, distinct counts, float32-exact
share) and the manifest totals. It rejects degenerate output: constant series,
fewer than 20 distinct values, a lattice spread under 10 steps, or a
float32-exact share above 0.10. `selftest.py` runs first in both build and
verify. It runs a synthetic round trip and 8 malformed-input rejections, and
checks that a tampered sample is caught.

## Choices and questionable points

- **One natural record.** The source has exactly one static recording
  (`imu_static/` holds only `dataset-calib-imu-static2` as `.bag` and `.npy`),
  so each primary series is one sample. That is below the soft ~5-sample
  guidance. Single-capture families have been accepted before when the source
  offers no second record. The recipe does not shard the recording into
  pseudo-samples (collect, don't prepare). The record is a bounded leading
  prefix: 15M of 79.96M rows, sized to about 120 MB per series against
  downstream's ~100 MB per-family need, which keeps the transfer under 1 GB
  instead of 5.1 GB.
- **Width honesty.** The values are int16 ADC codes times a non-dyadic scale.
  The publisher stores them only as float64; no integer code is published. In
  probes gyro_x was 0% float32-exact and accel_z 3–5%. This matches the
  accepted affine-lattice f64 families (e.g. the NIST linear-axis gyro family).
- **Sibling axes.** gyro_y and gyro_z share the lattice and process with gyro_x.
  The Strict v2 probe flagged gyro_z as a sibling clone of gyro_x (fdist 0.018),
  so only gyro_x is emitted. accel_z is the gravity axis (+1 g offset). accel_x
  and accel_y (tilt components near −1.4 and −0.4 m/s²) are the same quantity on
  the same lattice and are not emitted. In the probe, accel_x was *not* flagged
  as a sibling of accel_z (nearest fdist to anything 0.59), so it is a possible
  extension if the judge wants it. The screener asked for only gyro_x and
  accel_z.
- **Temperature** is excluded: it is float32-exact on a 1/512 °C lattice, and it
  is a slow auxiliary covariate.
- **Strict v2 probe** (author phase, 125,000 contiguous rows from row
  6,000,000, 1 MB per series, run through `zlsim.py gate` on a scratch
  manifest): verdict STRONG.
  - gyro_x: nearest fdist 0.190, to a mendeley motor temperature f64 family
    (d_bf 0.067, so not a clone). best_bf 15.5, production gap −9.4%.
  - accel_z: nearest fdist 0.212 (d_bf 0.47), best_bf 10.3, gap +0.4%.
  - The full-size build must be re-gated.
- **Calibration.** The data are raw (uncalibrated) sensor output. The page's
  Kalibr results (gyro_bias, accel_scale Z 0.970) are not applied.
