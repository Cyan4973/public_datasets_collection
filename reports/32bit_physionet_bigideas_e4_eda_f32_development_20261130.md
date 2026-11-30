# PhysioNet BIG IDEAs Empatica E4 wrist EDA float32 development

## Outcome

Accepted `physionet_bigideas_e4_eda_f32`: all 16 Empatica E4 wrist electrodermal-activity (skin-conductance) recordings of PhysioNet's BIG IDEAs Lab Glycemic Variability and Wearable Device Data, release 1.1.2. Each sample is one participant's complete multi-day `EDA_NNN.csv` `eda` column, in microsiemens at a nominal 4 Hz, written as little-endian IEEE float32.

This is the first electrodermal-activity family in the corpus at any width (`new_quantity`). The only other Empatica E4 family is `physionet_wearable_exam_stress_e4_acc_i8`. It comes from a different PhysioNet project and a different sensor (the tri-axial accelerometer, stored as int8 counts). zlsim verdict OK. The nearest family is `figshare_dfl_bundesliga_position_tracking_f32` person_speed at distance 0.0759, whose compressor does 11.5% worse on this data than this dataset's own.

## Source and rights

- Source: PhysioNet `big-ideas-glycemic-wearable/1.1.2` (Cho, Kim, Bent and Dunn, 2023, doi:10.13026/zthx-5212; Bent et al., npj Digit. Med. 4, 89, 2021). Files come from the official anonymous mirror `physionet-open.s3.amazonaws.com`.
- `SHA256SUMS.txt` is pinned: 10,655 B, sha256 `61ca1494…cab1a`, 130 entries. Its set of `NNN/EDA_NNN.csv` entries must equal the 16 pinned files.
- The 16 EDA CSVs total 1,380,657,766 B (60.9 to 106.3 MB each). Each is pinned by size and SHA-256 in `scripts/eda_pins.py` and cross-checked against SHA256SUMS. Release 1.1.3 lists identical hashes for all 16 EDA files; it only changed food-log dates.
- License: Open Data Commons Attribution License v1.0 (ODC-By-1.0). The release ships `LICENSE.txt` (20,402 B, sha256 `86c0ad30…ab06`, listed in SHA256SUMS), byte-identical to the one in the accepted `physionet_wearable_exam_stress_e4_acc_i8` recipe. The project page states "Access Policy: Anyone can access the files, as long as they conform to the terms of the specified license. License: Open Data Commons Attribution License v1.0". `download.sh` saves the page and requires that text, the DOI, "Empatica E4" and the 4 Hz EDA sentence.
- Safety: de-identified human-subject data (participant IDs 001-016; PhysioNet states the observations were time-shifted). Demographics, glucose, food logs and the other E4 channels are never downloaded.

## Shape and conversion

- Natural record: one participant's `EDA_NNN.csv`, the complete E4 EDA export for that participant's 8-10 days of free-living wear. One sample per participant. This is the whole population; the release has no other EDA files.
- Conversion: drop the header `datetime, eda`, split each row at its single comma, strip spaces, parse the decimal and round once to binary32 (round to nearest even), and write the values little-endian in file order. There is no scaling, filtering, resampling, trimming or gap filling.
- Width: the upstream values are float32 numbers printed with 6 decimals. Above 16 µS they come back to exact float32 values (e.g. `50.101562` → 50.1015625), and float32 round-trips every published decimal. float32 is therefore the source's own width, neither widened nor lossy.
- Missing values: there is no sentinel. Blank, short, long, quoted, nan/inf or non-numeric rows are fatal in both build and verify. Exact 0.0 readings (device start, off-wrist) are genuine recorded values and are kept and counted. Device-off periods produce no rows; they are recorded as timestamp discontinuities, not filled.
- Timestamps are not emitted as a series. `filtered/<id>/timeline/pNNN.json` stores the first timestamp and every non-250 ms step `[row_index, previous_timestamp, timestamp, delta_us]`, so the full timestamp column can be rebuilt.
- Upstream quirk: p015's file is not in chronological order. Its first 24.7 h block (2020-07-24 07:07 to 07-25 07:51) is followed by a −472.7 h jump back to 07-05. Its last block (from 07-24 07:17) covers the same wall-clock span with different data. The rows are kept in file order as published.
- Degenerate rule (build and verify): fewer than 345,600 values, fewer than 256 distinct float32 values, or one value covering more than 50% of a sample. No sample came close to any limit.

## Accepted output

- Primary series: `e4_wrist_eda_us_f32` (role primary, native_numeric, float32 ieee754 LE)
- Samples: 16 (p001-p016)
- Primary values: 37,543,500
- Primary bytes: 150,174,000
- Minimum sample: 1,669,446 values (p003); maximum: 2,914,620 (p005); median: 2,528,034
- Recorded wear: 2,607.2 h (116-202 h per participant)
- Value range: 0.0 to 71.29 µS (p009); no negative values
- Exact 0.0: 0.002% to 4.76% per sample, 1.37% overall
- Most common value per sample: at most 6.73% (p013, 0.028186 µS off-wrist floor)
- Distinct float32 values per sample: 17,768 to 100,448
- Timestamp discontinuities: 141 (4-18 per participant), 1 backward jump (p015)
- Maximum float64→float32 rounding error: 5.0e-7 µS
- Aggregate sample SHA-256: `55b446d27601af56c38e9c8ee84074720e6159b60e6c4a9d3c41e7f298b7c9bf`
- zlsim: OK. Nearest is `figshare_dfl_bundesliga_position_tracking_f32:person_speed_f32` at 0.0759 (loss 0.1149); mode_share 0.0811.

## Judge checks

- Mechanics: `gate.py` returned PASS with no warnings.
- Reproducibility: I ran `verify.sh` myself and it passed (1:41). Both self-tests passed, with 26 corrupted variants rejected. All 16 samples are re-decoded independently and byte-compared, and the aggregate hash matches. `build.sh` reads only the pinned local downloads; none of the build or verify scripts make network calls.
- Bytes: I decoded p001, p009, p013 and p015 with `struct`.
  - Percentiles and maxima are physiological for EDA.
  - Spot rows, including the rows around p015's backward jump, match the CSV bit-for-bit.
  - float32 round-trips the 6-decimal source on all 7.08M rows of p009, p013 and p015.
  - The lattice analysis shows no widened integer code: fine 0.001281/0.000267 steps near zero, dense irregular spacing above.
  - The longest constant run is 10,110 rows (p015, off-wrist).
- Duplication: a sliding 64-value window scan over all 16 samples found 0 repeated segments within or across samples. A direct aligned comparison of p015's two time-overlapping blocks found 0 equal rows out of 353,710, so they are distinct data, not a copy.
- Timeline: segment endpoints rebuilt from the timeline files match every discontinuity for all 16 participants. The only temporal overlap is the p015 block described above.
- Rights: I read LICENSE.txt (ODC-By text, hash matches the pin and SHA256SUMS) and found the access-policy and license statements in the saved project page. There are no credentials in any script.
- Novelty: `novelty.py` with the URL, the terms, `--type electrodermal_activity`, `--instrument` and `--archive` found no EDA, skin-conductance or GSR family in recipes, registry, ledger or downstream. `--vocabulary` has no EDA measurement type.
