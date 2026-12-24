# UOEMD motor temperature channel float64 development

## Outcome

Accepted `mendeley_uoemd_motor_fault_frame_accel_thermocouple_f64`. It is the
motor temperature channel, MATLAB `data(:,5)`, of the University of Ottawa
Electric Motor Dataset, UOEMD-VAFCVS (Mendeley Data `msxs4vj48g` v2). Every
recording is collected, and the values are kept as native float64.

The dataset id was assigned by the driver. Despite its `frame_accel_thermocouple`
wording, the recipe emits only the temperature channel, and the depositors do
not document the sensor type. The manifest `name`, `description` and README say
this explicitly. The id cannot be fixed inside the recipe because the gate
requires it to match the directory name.

## Source and rights

- Source: Mendeley Data record `msxs4vj48g` version 2, DOI 10.17632/msxs4vj48g.2,
  published 2026-02-09.
- The whole-dataset zip `msxs4vj48g-2.zip` is 1,386,524,669 B, S3 ETag
  `"4b3dd7cdb2609eec20dc1b75e4a7e2c8-7"`, served through an anonymous public 302 to a
  presigned S3 URL.
- Only bytes 791,863,721-1,386,524,668 (594,660,948 B) are fetched. They hold
  the 128 contiguous `3_MatLab_Data_Files/*.mat` members and the central directory.
- Each member is validated against the pinned central-directory entry, the
  CRC-32, and the publisher sha256 from the API.
- License: CC BY 4.0. The API JSON for this exact record and version has
  `data_licence.short_name = "CC BY 4.0"`, url
  `http://creativecommons.org/licenses/by/4.0`. `download.sh` re-checks the
  licence, DOI, version and all 128 pinned names, sizes and sha256 on every run.
- The API description documents the column order: "the first, third and
  fourth columns are accelerometer data, the second column is acoustic data,
  and the fifth column is temperature data".

## Shape and conversion

- Natural record: one 10-s, 42 kHz recording (420,000 rows) of one motor state x
  speed profile x load.
  - Motor states: healthy, rotor unbalance, rotor misalignment, stator winding,
    voltage unbalance, bowed rotor, broken rotor bars, faulty bearing.
  - Speed profiles: constant 15/30/45/60 Hz, and the sweeps 15→45, 30→60,
    45→15 and 60→30 Hz.
  - Loads: unloaded and loaded.
- Decoding the MAT v5 file:
  1. Read the 128-byte header.
  2. zlib-inflate the miCOMPRESSED element to a miMATRIX.
  3. Select variable `data` by name.
  4. Require real double, dims [420000, 5], miDOUBLE 16,800,000 B.
- Bytes 13,440,000-16,800,000 of the column-major real part are copied
  unchanged as little-endian IEEE-754 float64. There is no rescaling or
  rounding.
- Values are ADC codes x step, exported rounded to 6 decimals. None round-trips
  through float32, so float64 is the stored width. The accepted
  `mendeley_uottawa_bearing_varspeed_encoder_pulse_voltage_f64` decimal-lattice
  family set the same precedent.
- Columns 1/3/4 (accelerometers) and column 2 (microphone) are excluded, so the
  recipe adds neither vibration-lattice nor KAIST-microphone neighbours.

## Accepted output

- Primary series: `motor_temperature_col5_f64` (float64 LE, ieee754)
- Samples: 128, the full 8 x 8 x 2 grid
- Values: 53,760,000, 420,000 per sample
- Bytes: 430,080,000, 3,360,000 per sample
- Range: 25.035516-47.989051 deg C. Per-file means are 26.7-46.4 deg C; most are
  27-28 deg C, and the hot unloaded S_W and K_A runs sit at 41-46 deg C.
- Distinct values per file: 72-117. Mode fraction: 0.048-0.154.
- Pooled distinct values: 685, all on 0.010243 + k x 0.032884721 deg C
  (k = 761..1459), max residual 3e-5 code.
- Strict v2: OK. The nearest family is
  `dandi_000217_findley_mouse_sniff_sensor_voltage_f64` (fdist 0.1768, d_bf 0.34,
  c_top3 0.625). best_bf is 16.56 with top op `zl.range_pack`, gap_pct 0.11.
  There are no redundant, sibling-clone, fill or interleave warnings.

Character of the material: each recording is a slowly varying level plus
roughly white ADC noise. The noise SD is 3.2-7.5 codes, lag-1 autocorrelation is
0.03-0.31, and the level drifts -19 to +4 codes over 10 s. EMI-like excursions
put 0.3-2.7% of samples more than 15 codes from the median. As training
material, this is a quantized near-DC float64 sensor stream with decimal-lattice
doubles, not a dense dynamic signal.

## Judge checks

- `gate.py staging/<id>`: PASS with no warnings.
- `bash staging/<id>/verify.sh`: PASS in 14 s. It runs the independent MAT walker,
  byte-compares all 128 samples, refits the lattice from scratch, and checks the
  grid, duplicates and manifest totals.
- `build.sh` uses only local files: no curl or http calls; inputs are
  `downloads/<id>/mat` and `scripts/members.tsv`.
- Bytes, checked with my own struct scripts under `/tmp/autocollect/<id>/`:
  - Value-level checks on 6 samples: exponents 1027/1028 match values in
    [16, 64); 0 of 20,000 values per file round-trip through float32;
    delta-code histograms and autocorrelation at lags 1-10,000.
  - A scan of all 128 samples: per-file noise SD, drift and excursion counts.
  - Window hashing of 500-step delta sequences at 4 positions per file: no
    collisions, so no near-duplicate recordings.
- Index claims (min, max, distinct, mode, lattice codes, float_format, byte
  total) were recomputed and match the manifest text exactly.
- Licence and column semantics were read from the downloaded API JSON.
- No credentials or tokens appear in any script.
- Novelty:
  - `novelty.py --url` crashes inside the tool ('Invalid IPv6 URL', while
    parsing an existing corpus URL), whatever URL is passed.
  - `--terms` (msxs4vj48g, uoemd, electric motor dataset, marathon electric,
    spectraquest, motor temperature, induction motor) matched only this staging
    recipe and its ledger row.
  - A repo grep outside `.data/` found no other recipe using the record.
  - `--type motor_temperature_sensor` and `--instrument` return 0 matches.
  - `--archive mendeley_data` returns 10 families; the only same-lab one is the
    uOttawa bearing encoder, a different record, rig and quantity.
- Labelled `new_source`, not `new_modality`, because 64-bit temperature sensor
  series already exist (noaa_coops air and water temperature).
