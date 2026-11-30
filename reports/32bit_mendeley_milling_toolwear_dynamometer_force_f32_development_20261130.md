# Mendeley milling tool-wear dynamometer force float32 development

## Outcome

Accepted `mendeley_milling_toolwear_dynamometer_force_f32` from Mendeley Data deposit zpxs87bjt8, version 3: *Multivariate time series data of milling processes with varying tool wear and machine tools* (T. Stiehl, LUH IFW; data article doi:10.1016/j.dib.2023.109574).

This is the first machining cutting-force family in the corpus. The nearest related family, `bosch_cnc_milling_ciss_vibration_i16`, is 16-bit accelerometer vibration: a different sensor, quantity and width. Force waveforms already exist at 32 bits, but from different processes (human-gait force plates and crash-barrier load cells), so the novelty is a new quantity rather than a new modality.

## Source and rights

- Source: Mendeley Data public API record `https://data.mendeley.com/public-api/datasets/zpxs87bjt8` (id zpxs87bjt8, version 3, DOI 10.17632/zpxs87bjt8.3, published 2023-11-05).
- Deposit size: 6,419 files (6,418 run `.h5` files plus `filelist.csv`), 10,621,168,188 bytes.
- `filelist.csv`: pinned, 241,722 bytes, sha256 `a9d974cd…b5cb`.
- License: CC BY 4.0. The API record's `data_licence` is short_name 'CC BY 4.0', full_name 'Creative Commons Attribution 4.0 International', url creativecommons.org/licenses/by/4.0, attached to the author's own deposit.
- Access: anonymous GETs (302 to public S3). `download.sh` re-validates licence, version, DOI and file count on every run.

## Shape and conversion

- Natural record: one milling run file `M<m>T<t>R<r>C<c>VB<vb>.h5`.
- Each sample is the run's complete `/signals_sensor/force_sensor_{x,y,z}` array. These are native IEEE float32 HDF5 datasets of shape (1, n), chunked and deflate-compressed.
- Decoding uses the recipe's pure-stdlib HDF5 reader (`scripts/mill_h5.py`, with a synthetic self-test). Values are written bit-exactly as little-endian float32, one sample per run and axis.
- Not emitted: `time_sensor` (a pure time axis) and the 500 Hz `/signals_machine` controller group (different quantity and rate).
- Selection: for each tool T1–T9, runs are sorted by run number and 33 are kept at rank positions `round(i*(n-1)/32)`. This includes every tool's first and last run and gives 99 runs per machine, VB 3–160 µm (T8 starts at VB 34 upstream).
- `download.sh` rebuilds `runs.tsv` from the fresh API record and `filelist.csv` and requires a byte-exact match. Every file is pinned by size and sha256.

## Accepted output

- Primary series: `force_sensor_x_f32`, `force_sensor_y_f32`, `force_sensor_z_f32`.
- Samples: 297 per series, 891 in total.
- Primary values: 99,271,800 (33,090,600 per series).
- Primary bytes: 397,087,200 (132,362,400 per series).
- Run lengths: 110,250 (all 99 M1 runs), 112,850 (all 99 M2 runs), 111,150 (98 M3 runs) and 111,000 (M3T8R1). Median 111,150.
- Value ranges:
  - x: −1,511.3 to 1,608.7 N, per-run mean 127–480 N
  - y: −1,044.9 to 1,180.7 N, per-run mean −17.5 to 223 N
  - z: −511.4 to 518.3 N, per-run mean −58 to 24.5 N
- Download: 297 files, 492,084,664 bytes (about 81% kept as primary bytes).

## Value structure (judge finding)

All runs share one generation mechanism: value = ADC count × fixed step + a smooth per-run drift-compensation offset. Over a run, that offset moves from about 0 N to about 0.06 N, linearly or along a gentle curve.

- The ADC step is 0.159225 N on M1 and M3 and 0.127380 N on M2. The ratio is exactly 5:4, which points to a different amplifier measuring range on M2.
- The few low-uniqueness samples (lowest: M1T2R400 x at 22.4% unique; M1T2R39 x at 45.6%) are runs whose drift term is near zero, so more floats coincide. They are not a coarser grid, a different process, or a stuck signal.
- The README caveat calls this a "coarser grid". The mechanism above is the accurate description.

The 5:4 step difference is treated as instrument-range variation within one material:

- the drift term keeps most floats off the exact lattice;
- magnitudes match across machines;
- the 532 Hz tooth-passing frequency is the same on all three machines.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, run by the judge: exit 0 in 39 s.
  - Self-test OK.
  - All 297 downloads re-hashed, all 891 samples re-decoded and byte-equal.
  - 25 kHz time axis confirmed.
  - Longest run of identical consecutive values: 9.
- Independent decode cross-check, without the recipe's HDF5 reader: brute-force zlib scan of 8 files (M1T1R1, M1T2R400, M1T2R609, M1T3R638, M2T5R1, M2T6R378, M3T8R1, M3T8R560, M3T9R609).
  - Each file holds exactly 4 deflate streams of length 4n.
  - Three equal the x/y/z samples byte for byte; the fourth is `time_sensor` (0 to about 4.41 s in 4e-5 steps).
- Physical plausibility:
  - About 0 N at head and tail (tool not cutting), cutting force in the middle.
  - Autocorrelation peak at a 47-sample lag (532 Hz, 4 edges at about 8,000 rpm) on all machines.
  - x DC rises with wear.
- Bytes:
  - Trailing-zero bit counts are geometric, so the full float32 mantissa is used and the width is native.
  - All sample digests are distinct; there are no fill warnings.
  - Lattice step and drift were measured on every sample.
- Rights: read `data_licence` in the locally downloaded API record. No credentials or network access in the build or verify path.
- Novelty:
  - `novelty.py --url data.mendeley.com/datasets/zpxs87bjt8` found no URL match.
  - Terms (milling, dynamometer, tool wear, cutting force, process force, Stiehl) matched only the Bosch CISS vibration families.
  - `--type machining_cutting_force` / instrument / archive returned 0/0/0.
  - Measured zlsim breadth is OK, with nearest distances x 0.0749, y 0.0753, z 0.0852.
