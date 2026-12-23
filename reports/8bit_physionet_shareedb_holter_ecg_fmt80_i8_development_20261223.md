# PhysioNet SHAREE Holter ECG lead III format-80 int8 development

## Outcome

Accepted `physionet_shareedb_holter_ecg_fmt80_i8`. It holds lead III, the first stored signal, of 24 complete nominal-24-hour ambulatory Holter ECG recordings from the PhysioNet SHAREE database 1.0.0. The values are the recorder's native 8-bit WFDB format-80 stored values in signed int8.

This is a new source within the known surface-ECG modality. The only other 8-bit ECG in the local corpus is `mitbih_arrhythmia_u8`, and downstream has `mitbih_*_u8`. Both are 360 Hz MIT-BIH data locally requantized from 11/12 bits. SHAREE is a genuine 8-bit acquisition: 128 Hz, 35 adu/mV, ambulatory 24 h, with the recorder's own pairwise sample-and-hold structure. Strict v2 does not place it near any MIT-BIH family.

## Source and rights

- Source: PhysioNet "Smart Health for Assessing the Risk of Events via ECG Database" v1.0.0, doi:10.13026/C2RC7C (Melillo et al., PLoS ONE 2015). There are 139 hypertensive outpatients aged 55+, from the University Hospital Federico II, Naples.
- Data host: PhysioNet's official anonymous open-data bucket, `https://physionet-open.s3.amazonaws.com/shareedb/1.0.0/`.
- Pins:
  - `RECORDS` (834 B, sha256 `e05a2ab3…1680`) and `SHA256SUMS.txt` (31,647 B, sha256 `1df9c787…ea77`).
  - The 24 `.hea` and `.dat` files, each by size and by the SHA-256 listed in the release SHA256SUMS.
- License: Open Data Commons Attribution License v1.0. The project page says: "Anyone can access the files, as long as they conform to the terms of the specified license." There is no credentialing or data use agreement.
- Safety: the records are de-identified. `info.txt` (demographics and outcomes) and the `.qrs` annotations are never downloaded. Header start times are not copied into the outputs.

## Shape and conversion

- Natural record: one complete Holter record (`<rec>.dat`, interleaved III/V3/V5 3-byte frames). One sample per record, lead III only.
- Decode: take bytes 0, 3, 6, … of the `.dat` and write `byte XOR 0x80` (= byte − 128) as int8. That is the WFDB digital value. Physical voltage = (v + 5)/35 mV. Nothing is rescaled, resampled, clipped, filled or trimmed.
- Validation per record:
  - `.dat` size = 3 × frames;
  - the 16-bit WFDB checksum of all three leads equals the header value;
  - the first frame equals the header initial values (0, 10, 20).
- Selection: all 139 headers share the same geometry (3 signals, format 80, 8-bit ADC, 128 Hz, III/V3/V5) but carry three calibrations: 48 at 35(−5)/mV, 75 at 36 and 16 at 39. Only the 48 gain-35 records are used, so every code means one voltage. Every 2nd of them in RECORDS order gives 24.
- Missing values: −128 (WFDB invalid) is kept in place and counted per record. Every record ends with a run of at least 256 values (2 s) of end-of-recording fill. 02274 and 02285 contain about 50 lead-off runs each. The saturation codes +127 and −127 are kept and counted.

## Accepted output

- Primary series: `sharee_holter_ecg_lead_iii_fmt80_i8` (int8, little-endian, native_numeric)
- Samples: 24
- Primary values = bytes: 251,692,032
- Minimum sample: 9,792,128 values (02359)
- Median sample: 10,437,248 values
- Maximum sample: 11,059,328 values (02050, 02059, 02078, 02285)
- Invalid (−128) values: 24,793 (0.0099%); +127: 6,828; −127: 26; distinct codes overall: 256
- Downloaded `.dat` bytes: 755,076,096 (all three leads must be fetched to keep one)
- Aggregate sample SHA-256: `7a0673c972977f94d1a1cbed75068bf30255a05632743e1430c5a0c49daec614`
- Strict v2: OK. best_bf 2.878 (zl.delta_int), gap_pct −4.12. Nearest family is `tr_train:homehar_esp32c6_csi_iq_i8` at fdist 0.383; it is not a clone.

## Judge checks

- `gate.py`: PASS, no warnings. Its realized totals match the manifest.
- `verify.sh`: re-run by the judge, exit 0 in 10 min 48 s. Its aggregate SHA-256 equals the build's. `build.sh` has no network access.
- Selection: fetched all 139 release headers (about 20 KB) into /tmp and re-ran `sharee_discover.py`. It gave the 48/75/16 calibration split and "matches pins".
- Bytes: stdlib inspection of all 24 samples.
  - Per-record values: sd 5.0 to 11.1 codes, H0 3.15 to 4.57 bits, 122 to 256 distinct codes, largest single-code share at most 0.31, flat 1 s windows at most 0.065%.
  - Printed windows show P-QRS-T beats at about 70 bpm, with R peaks of +20 to +69 codes.
  - The invalid and saturation runs were located and look like genuine lead-off or clipping episodes.
  - Phase-aligned value pairing (30 to 60% of even-indexed samples repeat) is in the source. The de-interleave is proven correct by the 3-lead checksums.
- Rights: read the saved landing page's Access block myself (ODC-By v1.0, "Anyone can access the files"). Grepped every script for credentials and found none. No `info.txt` or `.qrs` is in the download directory.
- Novelty: `novelty.py` was run through a /tmp wrapper because an unrelated malformed corpus URL crashes `urlparse`. No shareedb use was found anywhere. `--type surface_biopotential` lists 7 families, and the same instrument line and archive collection have none.
- Safety flags (sensitive and personal = true) match the accepted PhysioNet clinical waveform precedents (`physionet_mimic3wdb_abp_i8`, `physionet_charis_icp_i16`).
