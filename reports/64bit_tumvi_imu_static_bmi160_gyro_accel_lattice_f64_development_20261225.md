# TUM VI imu-static float64 IMU lattice development

## Outcome

Accepted `tumvi_imu_static_bmi160_gyro_accel_lattice_f64`. It collects the TUM VI benchmark's imu-static calibration recording: the sensor rig's MEMS IMU (a Bosch BMI160 according to Schubert et al., IROS 2018) stood motionless for 111 hours, logging at 200 Hz, for Allan-variance noise and bias-random-walk estimation.

This family is distinct from the accepted TUM VI and TUM-VIE recipes (`tumvi_euroc_1024_cam_frames_u16` and `tumvie_prophesee_gen4_events_xy_u16`), which collect 16-bit camera frames and event addresses from other files. At 64 bits the only other rate-gyro family is the NIST machine-tool linear-axis gyro, which records a moving carriage on a 0.005 deg/s lattice. This recipe is the static noise and bias-drift regime of a consumer MEMS IMU, on int16 ADC lattices with non-dyadic scales.

## Source and rights

- Source: `https://cdn3.vision.in.tum.de/tumvi/imu_static/dataset-calib-imu-static2.npy` (302 redirect to cdn2)
- Full file: 5,117,720,464 bytes, last modified 2018-04-03, published MD5 `a1c62269c620a77b7c4b902887a26f54`. download.sh checks the MD5 and the HEAD size as version pins.
- Fetched prefix: bytes 0–960,000,079 (80-byte NPY v1.0 header plus 15,000,000 rows × 8 float64)
- Prefix SHA-256: `82cabcdf0b8ccce59e46d90eec05791618034c369388d48de5f26cd2c2b222dc`. Six window SHA-256s and the exact header are also pinned.
- License: CC BY 4.0. The dataset page's License section says "All data in the Visual Inertial Dataset is licensed under a Creative Commons 4.0 Attribution License (CC BY 4.0)". The same page documents imu-static and its numpy row layout `timestamp, gyro_x, gyro_y, gyro_z, accel_x, accel_y, accel_z, temperature`.

## Shape and conversion

The natural record is the single continuous imu-static recording, and the source publishes no second static recording. The recipe keeps the leading 15,000,000 whole rows (about 20.9 h) as a bounded contiguous subset, which keeps the download under 1 GB.

Columns 1 (`gyro_x`) and 6 (`accel_z`) are sliced from whole-row `array('d')` chunks and written unchanged as little-endian float64, in stored order. Column 0 (`timestamp`) is emitted as an auxiliary series.

Lattice membership is enforced in check_prefix, build and verify:
- gyro: k · radians(500/32768) rad/s
- accel: k · 9.81/8192 m/s²
- any non-finite value or non-increasing timestamp is fatal

The emitted values are never rebuilt from k·step. Index min/max come from the stored doubles.

Columns not emitted:
- `gyro_y` and `gyro_z`: symmetric siblings; the Strict v2 probe flagged gyro_z as a sibling clone of gyro_x.
- `accel_x` and `accel_y`: horizontal tilt axes on the same lattice.
- `temperature`: 100% float32-exact on a 1/512 °C lattice.

## Accepted output

- Primary samples: 2 (one per series)
- Primary values: 30,000,000
- Primary bytes: 240,000,000
- `gyro_x`: 15,000,000 values; 0.023169501483689375 to 0.03648530693408557 rad/s; k 87–137; 50 distinct values; float32-exact share 0.0; SHA-256 `130d6ffcc8a03c91741cc60fa337a794b6762c9713941833394d0bbc85a0e9fe`
- `accel_z`: 15,000,000 values; 10.360854492187501 to 10.584788818359376 m/s²; k 8652–8839; 186 distinct values; float32-exact share 0.040057; SHA-256 `c8363fb1b4cef3deaf3fff81f106daf937b6b11048f1c5cad7a21ccc45099345`
- Auxiliary `timestamp`: 15,000,000 values, 0.0 to 75236.575509 s, dt 4.984–5.048 ms, no gaps; 120,000,000 bytes
- Strict v2 verdict: OK
  - gyro_x: best_bf 15.50 (range_pack), production gap −9.35%; nearest is mendeley_uoemd motor_temperature_col5_f64 at fdist 0.162, d_bf 6.65%
  - accel_z: best_bf 10.34, gap +0.39%; nearest is the same series at fdist 0.179, d_bf 47%
  - No redundant series, sibling clones, fill or interleave warnings

## Judge checks

- `gate.py` passed with no warnings.
- `verify.sh` succeeded when I ran it myself:
  - prefix SHA-256 pin OK
  - byte identity against a struct re-decode
  - exact index fields
  - non-degeneracy thresholds
- I compared 2,000 random source rows with the samples using struct: 0 mismatches for timestamp, gyro_x and accel_z.
- Distribution checks:
  - gyro_x: sd about 4.2 LSB around a 111-LSB bias; the top value covers 9.75%; window means are stable at 0.0295–0.0296 rad/s.
  - accel_z: sd about 17 LSB; slow drift from 10.475 to 10.456 m/s²; the top value covers 2.2%.
  - Both are genuine static-IMU noise, not fill or proxies.
- The other columns confirm the selection: gyro siblings are statistically identical and temperature is 100% float32-exact.
- Width: the publisher's native float64 is not float32-representable (0% for gyro, 4% for accel), and no integer code is published. Accepted affine-lattice f64 families set the precedent.
- I opened the TUM VI license page myself. It does not name the IMU model; BMI160 comes from the paper, as the recipe discloses.
- Novelty:
  - Term search finds TUM VI only in the 16-bit camera and event recipes; no manifest references the imu_static path.
  - `novelty.py --url` crashed on a corpus URL (a tooling bug), so I grepped manifests instead.
  - By `--type`, the same measurement type has only the NIST moving-axis gyro.
- Single natural record: the source has exactly one static recording, and each 120 MB sample is large enough to shard. zenodo_crab_giant_pulse_sigmf_ci16 is the single-capture precedent.
