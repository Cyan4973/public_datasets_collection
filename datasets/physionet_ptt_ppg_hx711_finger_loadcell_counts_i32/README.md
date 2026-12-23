# PhysioNet Pulse Transit Time PPG 1.1.0: HX711 finger load cell lc_1 (int32)

Raw HX711 24-bit ADC counts from load cell 1 (`lc_1`) of the multi-site
finger PPG rig in the PhysioNet **Pulse Transit Time PPG Dataset 1.1.0**
(Mehrgardt, Khushi, Poon, Withana, 2022; ODbL 1.0). The source has 22 healthy
subjects, each recorded sitting, walking in place and running, for 66
subject-activity records of about 8 min each.

`lc_1` is a TAL221 100 g miniature strain-gauge load cell between the
3D-printed finger clip and PPG sensor 1. It measures the mechanical attachment
force of the sensor on the left index finger: a tare offset plus force
changes driven by the pulse wave and by motion. The cell is read by an Avia
HX711 24-bit load-cell ADC that converts at 80 Hz. The ARM Cortex-M4 firmware
logs every sensor on a 500 Hz grid, so each conversion appears on about 6
consecutive rows (probe mean hold run 5.8).

## Output

- One series, `ptt_ppg_hx711_lc1_finger_attachment_counts_i32`: little-endian
  int32, one `.bin` per record (`s<N>_<activity>.bin`), in canonical order
  (subject 1..22, then sit < walk < run).
- Expected: 66 samples, 16,217,132 values, 64,868,528 bytes. These figures are
  WFDB header sample counts of 242,126 to 275,656 rows per record; `build.sh`
  confirms them and `verify.sh` checks the manifest against the realized
  output.
- Index: `index/<id>/samples.jsonl` holds per-sample `min`/`max` taken from the
  stored int32 values, plus `distinct`, `mode_share`, `mean_hold_run`,
  `sha256` and the source file hash. Ingest stats, per-record stats and
  exclusions are in `filtered/<id>/ingest_stats.json`.

## Conversion

1. `download.sh` fetches the 66 record CSVs (2,663,993,933 B) plus
   `SHA256SUMS.txt`, `RECORDS`, `README.txt` and `LICENSE.txt` from the
   anonymous PhysioNet open-data S3 mirror.
   - Transfers are resumable (`.part` files with curl `continue-at -`) and
     bounded by stall detection only, never by `--max-time`.
   - Every file is pinned by SHA-256 in `scripts/csv_files.tsv`. That table is
     cross-checked against the release `SHA256SUMS.txt` and `RECORDS`.
   - The release has 67 objects under `csv/`. The 67th, `subjects_info.csv`,
     holds demographics and blood pressure; it is not a record and is not
     fetched.
2. `build.sh` reads each CSV as a stream with the `csv` module.
   - The 20-column header must match exactly in every file, and the script
     finds `lc_1` by its header name.
   - Each `lc_1` cell must match `^-?[0-9]+$` and lie in -8388608..16777215.
   - Values are written as `<i4` in stored row order.
   - Nothing is tared, calibrated, filtered, resampled or de-duplicated.
3. `verify.sh` re-parses every CSV independently (manual byte splitting and
   `struct` packing, no `csv` module). It then compares the sample bytes,
   every index field, the exclusions, the aggregate SHA-256, the floors and
   the manifest totals.

### Code space

The HX711 outputs 24-bit two's complement words. Every realized value is
positive (4,531,006 to 8,654,626), and s8_sit sits entirely above 0x7FFFFF
(max 8,654,626), so the rig firmware logged the words in an offset or unsigned 24-bit
code space, not sign-extended. The range check therefore accepts the union of
both 24-bit interpretations; any value outside it is fatal. The int32 top byte
is 0 throughout.

### Sample-held repeats

The roughly 6-row runs come from the rig's 500 Hz logging of an 80 Hz ADC, as
the release README documents. They are part of the native published stream
and are kept as published. This recipe adds no repeats and removes none.

### Missing or degenerate policy (identical in build and verify)

- **Fatal:** a wrong header, a row without exactly 20 fields, or an empty,
  non-integer or out-of-range `lc_1` cell. The files are SHA-256 pinned, and
  none of these defects are expected.
- **Excluded whole and listed:** a record with fewer than 100,000 rows, one
  value on 80% or more of its rows (disconnected cell), more than 1% of rows
  on a rail code (0, 0x7FFFFF, 0x800000, -0x800000, 0xFFFFFF; saturated or
  pinned cell), fewer than 1,000 distinct codes, a span under 1,000 codes, or
  a payload identical to an earlier record.
- More than 10% of records excluded is fatal.
- **Excluded records (realized build, 2026-12-22): none.** All 66 records
  passed. Across the full records: at least 30,558 distinct codes per
  record, a top-value share of at most 0.0165%, zero rail-code rows, and
  242,126 to 275,656 rows per record. `ingest_stats.json` lists the
  per-record statistics. The authoring probe of three 40 KB windows per
  record had predicted this.

### Realized output

66 samples (22 subjects x sit/walk/run), 16,217,132 int32 values and
64,868,528 B, exactly the WFDB header row counts. Aggregate output SHA-256:
`3c0b0dd3…acaf8`. Global range 4,531,006 to 8,654,626. Two records go above
0x7FFFFF: s8_sit, where 244,770 of 244,770 rows are above it, a single
contiguous offset level, and s8_run, with 144 rows above it. The mean hold run
is 5.81 rows. verify.sh reproduces every byte with its independent parser.

## Scope choices

- **`lc_2` is not emitted.** It is the load cell on PPG sensor 2: the same
  HX711, the same regime and the same units, so it is a symmetric sibling.
  One representative series avoids sibling clones.
- **Not used:** the WFDB `.dat` copy, which requantizes every channel to
  12-bit format 212. Only the CSV release keeps the native counts.
- **Not emitted:** the time, ECG, PPG, temperature and IMU columns.

## Novelty and breadth

- `tools/autocollect/novelty.py --terms hx711 "load cell" pulse-transit-time
  "attachment pressure"` matches only `nhtsa_vehdb_ncap_barrier_loadcell_force_f32`
  (crash-barrier force in newtons at 10 kHz, float32). That is a different
  quantity and regime.
- Nothing in `datasets/`, the registry or the ledger references this source.
- An early Strict v2 probe (`zlsim.py gate`) on four 24k-row chunks (s1_sit,
  s5_walk, s10_run, s20_sit) returned **STRONG**: nearest family
  `tr_train:appl_temp` at fdist 0.605, no clone, best_bf about 12.5,
  `zl.delta_int` top operation.
- Strict v2 (`zlsim.py gate`) on the realized 66-sample output also returns
  **STRONG**: best_bf 11.97 with `zl.delta_int`, nearest families
  `tr_train:appl_temp` (fdist 0.545), `tr_train:metadata_epoch_u32` (0.636)
  and `local:nvd_cves_recent:nvd_published_at` (0.693). There are no clones
  and no sibling, fill or interleave warnings.
- The nearest regime risks flagged at screening were the 24-bit ABR/PCM clone
  precedent and the earthscope `*_counts_i32` families. Neither came within
  the probe's top-10 neighbours.

## License

ODbL 1.0, from the release `LICENSE.txt` (first line
`## ODC Open Database License (ODbL)`, sha256 bcdfcd4f…) and the README line
`License: Open Data Commons Open Database License v1.0`. The project page
states: "Anyone can access the files, as long as they conform to the terms of
the specified license." Credit the dataset with the citation in
`manifest.toml` and keep the ODbL notice.

## Scripts

- `download.sh`, `build.sh`, `verify.sh`: entry points. Each supports
  `DATA_DIR` (default `.data`) and writes logs under `$DATA_DIR/logs/<id>/`.
- `scripts/ptt_loadcell.py`: the `selftest`, `plan`, `check-downloads`,
  `build` and `verify` subcommands. Pure standard library.
- `scripts/csv_files.tsv`: the pinned record, path, size and SHA-256 table.
