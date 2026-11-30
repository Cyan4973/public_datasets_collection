# Boreas Aeva Aeries II FMCW lidar reflectivity float32 development

## Outcome

Accepted `boreas_aeva_fmcw_lidar_reflectivity_f32`. It holds per-point calibrated reflectivity from the roof-mounted Aeva Aeries II frequency-modulated continuous-wave (coherent, 4-D) lidar of the UTIAS ASRL Boreas vehicle, from the Boreas Road Trip December 2024 campaign.

This family is distinct from the accepted `boreas_velodyne_alpha_prime_intensity_u8`. That recipe uses different objects (`<seq>/lidar/` Velodyne time-of-flight sweeps from 2020–2021), a different sensor, and an 8-bit integral intensity field. This recipe uses `<seq>/aeva/` frames and the sensor's native float32 reflectivity. No local or downstream family carries float32 lidar reflectivity.

Novelty kind: `new_content_same_modality`. Lidar return strength exists at 8 and 16 bits; the FMCW instrument class and calibrated float reflectivity are new. Measured breadth: OK (nearest downstream `h1__collection0._0.Q2elec`, distance 0.0569).

## Source and rights

- Source: public anonymous bucket `s3://boreas` (AWS Open Data, `arn:aws:s3:::boreas`), served over HTTPS from `boreas.s3.amazonaws.com`.
- Pinned objects: 174 `<sequence>/aeva/<timestamp_us>.bin` files. Each has its key, size and MD5 (a single-part ETag) in `sources.tsv`. Total 499,031,640 bytes.
- License: CC BY 4.0.
  - pyboreas `DATA_LICENSE.md`: "The Boreas and Boreas Road Trip datasets are licensed under a Creative Commons Attribution 4.0 International Public License ("CC BY 4.0")."
  - The pyboreas README ties Boreas-RT to the Aeries II FMCW lidar.
  - The AWS registry entry lists CC BY 4.0 with no account required.
  - `download.sh` aborts if the license sentence disappears, and `verify.sh` re-checks the local copy.
- Field order: from the pyboreas `utils.load_lidar` docstring (dim=10: x, y, z, radial velocity, intensity, signal quality, reflectivity, time, then an 8-byte point_flags word). `download.sh` aborts if it changes.

## Shape and conversion

- Natural record: one complete Aeva frame file (about 10 Hz).
- Selection: in each of the 29 `boreas-2024-12-DD-HH-MM` drive sequences (1,694–11,240 frames each, 178,387 total), sort frames by timestamp and take indices `floor((2k+1)n/12)` for k = 0..5.
- Exclusions:
  - the calibration run `boreas-2024-12-05-13-36-aeva-lidar-calib`
  - the 2022-08 `aeva_without_intensity` layout
  - the 2025 campaigns
- Conversion: each frame is N × 40-byte little-endian records. The 4 bytes at offset 24 (float32 reflectivity) are copied bit-for-bit, in point order, into one sample per frame.
- Not emitted:
  - x/y/z
  - radial_velocity (1/256 m/s lattice)
  - intensity and signal_quality (low cardinality)
  - time and flags
- Policy: there is no sentinel. Any of the following is fatal, with the same rules in download, build and verify:
  - a non-finite value in any field
  - negative reflectivity
  - |x|, |y| or |z| > 1000 m
  - |radial_velocity| > 300 m/s
  - time outside [0, 1e9]
  - fewer than 10,000 points, or a size that is not a multiple of 40

  None fired. Nothing is clipped.

## Accepted output

- Sequences: 29 (3, 4, 5, 10 and 23 December 2024).
- Primary samples: 174.
- Primary values: 12,475,791. Primary bytes: 49,903,164.
- Sample size: minimum 12,511 values, median 76,174.5, maximum 123,266.
- Reflectivity:
  - min 0.0796, median 12.92, p90 36.8, p99 6,972, p99.9 72,607, max 1.2549e8 (in `boreas-2024-12-23-16-44__1734990376000247`).
  - 205,369 values exceed 1e3; 42 exceed 1e6 (in 4 frames) and 21 exceed 1e7; 98 frames peak above 1e5.
  - No zeros.
- Distinct float32 values: 1,739,105 overall; 0.53–0.83 distinct ratio per frame; maximum mode share 0.105%.
- Download: 499,052,656 bytes (10% extraction ratio).

## Judge checks

- `gate.py`: PASS with no warnings. `verify.sh`, which I ran myself: ok, with the totals above.
- Layout: I decoded all eight fields of five frames from different days with `struct.iter_unpack('<8fQ')`.
  - Range 3.3–197 m.
  - Radial velocity -48 to +10 m/s.
  - Intensity -74 to -12 dB.
  - Time 6.4e6–9.97e7 ns, inside the 100 ms frame.

  Field 6 is therefore reflectivity.
- Bit usage: across all samples the biased exponents span 123–153 and the low byte is near uniform, so the width is honest and not hollow.
- Tail: the points above 1e6 lie at a range of 2.1–2.5 m with low signal quality, and the >1e3 points of the highest-tail frame lie at 3.4–7.8 m. This is the sensor's own near-range calibration output, kept as reported.
- Homogeneity: per-frame medians are 6.0–24.4 in every one of the 29 sequences. There is no scale break.
- Near-duplicates: none. Nearby same-sequence frames share at most 17% of their distinct values.
- Builder claims: I recomputed the tail counts, the population of 178,387, the pinned bytes and the point range from the samples and `sources.tsv`. All matched exactly.
- Rights: I opened the local DATA_LICENSE.md and fetched the pyboreas README and the AWS registry page myself. There are no credentials in the scripts. Only reflectivity is kept, so there is no personal data.
- Novelty: I ran `novelty.py` with the URL and terms, the vocabulary, and the breadth keys. Only the host matches (the Velodyne u8 sibling, different objects). There are no instrument-line or archive collisions, and no other f32 lidar reflectivity exists.
- Volume: 49.9 MB is below the ~100 MB downstream sub-sample. This is accepted on the precedent of the sibling Boreas recipe (55.6 MB) and the 46% of accepted recipes under 60 MB. The material is diverse (174 frames over 29 sequences), and the extraction ratio is inherent to the interleaved records.
