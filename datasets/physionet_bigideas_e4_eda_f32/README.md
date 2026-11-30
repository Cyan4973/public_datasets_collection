# physionet_bigideas_e4_eda_f32

Empatica E4 wristband electrodermal activity (skin conductance) from PhysioNet's
[BIG IDEAs Lab Glycemic Variability and Wearable Device Data 1.1.2](https://physionet.org/content/big-ideas-glycemic-wearable/1.1.2/)
(Cho, Kim, Bent and Dunn, 2023, doi:10.13026/zthx-5212). Sixteen adults
(35-65 years) wore a Dexcom G6 and an E4 for 8-10 days of free living.

## What is collected

- All 16 `EDA_NNN.csv` files (participants 001-016). The release has no other
  EDA recordings.
- One sample per participant: the whole `eda` column in file order, written as
  little-endian IEEE float32 (`pNNN.bin`). Unit: microsiemens, nominal 4 Hz.
- Values are parsed from the published decimals and rounded once to float32.
  The published numbers have at most 6 decimals on the E4's fine ADC lattice,
  and the float32 rounding error is below 1e-6 µS for values under 16 µS.
  `max_f32_abs_error` is recorded per sample.
- 0.0 readings at device start and while off-wrist are kept as recorded and
  counted (`zero_fraction` per sample). In range probes (24 x 8 KB per file)
  the zero fraction was 0-7.6% and no single value covered more than 7.6% of
  any probe. The build fails if one value covers more than 50% of a sample.
- The timestamp column is not emitted as a series. The recordings contain
  device-off or charging interruptions, and at least one backward clock jump
  (participant 015). Rows are kept in file order. Every step other than 250 ms
  is listed in `filtered/<id>/timeline/pNNN.json` as
  `[row_index, previous_timestamp, timestamp, delta_us]`, so the full
  timestamp column can be rebuilt from the first timestamp plus that list.
  The samples are not split at gaps: the natural record published upstream is
  the participant file.

## Realized output (build of 2026-11-30)

- 16 samples, 37,543,500 float32 values, 150,174,000 bytes; 1,669,446 to
  2,914,620 values per sample (median 2,528,034, about 116-202 h of wear).
- Exact 0.0: 0.002-4.8% per sample (1.37% overall). The most common value
  covers at most 6.7% of a sample (p013, 0.028186 µS, a near-zero
  off-wrist floor); no negative values. Distinct float32 values per sample:
  17,768 to 100,448. Max value 71.29 µS (p009).
- Timestamp discontinuities: 141 in total (4-18 per participant), one
  backward jump (p015). Forward gaps total 4-379 h per participant.
- Max float64->float32 rounding error: 5.0e-7 µS.

Not collected: ACC, BVP, TEMP, HR, IBI, Dexcom glucose, Food_Log and
Demographics.csv.

## License

Open Data Commons Attribution License v1.0 (ODC-By-1.0), open access. The
release ships `LICENSE.txt`, pinned by hash. The project page states "Anyone
can access the files, as long as they conform to the terms of the specified
license. License: Open Data Commons Attribution License v1.0".
`download.sh` saves that page and checks for the statement. Cite the dataset
DOI, Bent et al. 2021 (npj Digit. Med. 4, 89) and PhysioNet.

## Scripts

- `download.sh` fetches `SHA256SUMS.txt`, `LICENSE.txt` and the 16 EDA files
  (1,380,657,766 B) from the official PhysioNet open-data S3 mirror, plus the
  project page. It uses resumable stall-bounded curl. Every file is pinned by
  size and SHA-256 (`scripts/eda_pins.py`) and cross-checked against
  `SHA256SUMS.txt`. The script also checks each header and first row, then
  writes `download_inventory.json`.
- `build.sh` (`scripts/eda_build.py`) requires the `datetime, eda` header and
  exactly two well-formed fields per row. It emits
  `samples/<id>/e4_wrist_eda_us_f32/pNNN.bin`, `index/<id>/samples.jsonl`,
  `filtered/<id>/timeline/pNNN.json` and `filtered/<id>/ingest_stats.json`.
- `verify.sh` (`scripts/eda_verify.py`) re-decodes each file with an
  independent tokenizer (csv module, `datetime.fromisoformat`,
  `struct.pack('<f')`). It compares sample bytes, every index field, the
  timeline files, the stats and the manifest totals, and applies the same
  degenerate-sample rule as the build.

Both parsers self-test on a synthetic EDA file (`scripts/eda_synth.py`) and on
26 corrupted variants, which they must reject.

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/physionet_bigideas_e4_eda_f32/`.
