# PhysioNet PTT-PPG HX711 finger load-cell int32 development

## Outcome

Accepted `physionet_ptt_ppg_hx711_finger_loadcell_counts_i32` from the immutable PhysioNet Pulse Transit Time PPG Dataset 1.1.0, which is the latest version.

The series is the raw HX711 24-bit ADC output of load cell 1 (`lc_1`). This is a TAL221 100 g strain-gauge cell that measures how hard PPG sensor 1 presses on the left index finger. Each of the 66 subject-activity recordings (22 healthy subjects × sit, stationary walk, run; about 8 min each) becomes one sample.

No other corpus family uses this source. The only other load-cell family is `nhtsa_vehdb_ncap_barrier_loadcell_force_f32`, which holds crash-barrier force in newtons at 10 kHz as float32. That is a different quantity, scale and regime.

## Source and rights

- Source: `https://physionet-open.s3.amazonaws.com/pulse-transit-time-ppg/1.1.0/csv/s<N>_<sit|walk|run>.csv`, the official anonymous PhysioNet open-data mirror.
- Download: 66 record CSVs, 2,663,993,933 B. Each file is SHA-256 pinned in `scripts/csv_files.tsv`, which is cross-checked against the release `SHA256SUMS.txt` (sha256 `02b3393e…`) and `RECORDS`.
- Not fetched: `csv/subjects_info.csv` (demographics), the WFDB files and the schematic.
- License: ODbL-1.0.
  - The release `LICENSE.txt` (sha256 `bcdfcd4f…`) begins `## ODC Open Database License (ODbL)`.
  - The README states `License: Open Data Commons Open Database License v1.0`.
  - The project page says "Anyone can access the files, as long as they conform to the terms of the specified license."
- Use conditions: attribution and share-alike for adapted databases. The citation is in the manifest.
- Safety: the data are de-identified, open access and health-related. Only the load-cell counts are emitted.

## Shape and conversion

- **Natural record:** one complete subject-activity CSV. The sample is the `lc_1` column in stored row order on the rig's 500 Hz logging grid.
- **Parsing:** values are published as decimal integers. `build.sh` streams each file with the `csv` module, requires the exact 20-column header, locates `lc_1` by name, and requires `^-?[0-9]+$` within -8388608..16777215. It writes `<i4` with no tare removal, calibration, filtering, resampling or de-duplication.
- **Code space:** every value is positive, and the stream crosses 0x7FFFFF continuously (s8_run), so the firmware logged an offset/unsigned 24-bit code space. int32 is the smallest standard container, and its top byte is always 0.
- **Sample-and-hold:** about 5.8-row runs come from the rig's 500 Hz logging of an ~80 Hz HX711, which the release README documents. They are kept as published.
- **Excluded inputs:** `lc_2`, a symmetric sibling cell, is excluded. The WFDB `.dat` copy is format 212 (12-bit, lc_1 gain 0.0265/NU) and is not used.
- **Degeneracy screen:** checks for disconnected, saturated, low-distinct, low-span, short and duplicate records. It is identical in build and verify and excluded nothing.

## Accepted output

- Source records validated: 66 of 66
- Records excluded: 0
- Primary samples: 66
- Primary values: 16,217,132
- Primary bytes: 64,868,528
- Minimum sample: 242,126 values
- Median sample: 243,917 values
- Maximum sample: 275,656 values
- Global range: 4,531,006 to 8,654,626 counts. 244,914 values lie above 0x7FFFFF: all of s8_sit and 144 rows of s8_run.
- Distinct codes per record: 30,558 to 44,569
- Maximum mode share: 0.0165%
- Rail-code rows: 0
- Aggregate output SHA-256: `3c0b0dd3f4009b22bc0a8861e101d4b043cd8219cba3fb60802cecd5494acaf8`
- Strict v2: STRONG. best_bf 11.97 (`zl.delta_int`), nearest `tr_train:appl_temp` at fdist 0.545, gap_pct 15.08. No redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** the judge ran it. The selftest passes, every byte is reproduced by the independent manual-split parser, and the aggregate SHA matches.
- **build.sh:** reads only local `.data/downloads`.
- **Bytes:** inspected with `struct` from `/tmp/autocollect/<id>/`.
  - The int32 top byte is 0 in all values.
  - Per-record min, max, sd, distinct codes, hold runs and step distributions are consistent across 9 sampled records and with the ingest stats for all 66.
  - The 0x7FFFFF crossings in s8_run are smooth, with a maximum step of 77k and no wrap.
  - 2,000 random CSV rows of s8_run match the sample exactly.
  - The time column steps exactly 2 ms.
  - All 66 payload hashes are distinct.
- **12-bit WFDB claim:** confirmed by fetching `s10_run.hea`. lc_1 is `212 0.0265…(-166527)/NU 12`, so the CSV is the only native-resolution source and the 2.4% extraction ratio is justified.
- **License:** checked against the local LICENSE.txt and README lines and the live project page (ODbL v1.0, open access).
- **Credentials:** none in the scripts.
- **Novelty:**
  - `novelty.py --url physionet.org/content/pulse-transit-time-ppg`: no match.
  - `--terms`: only the NHTSA barrier load cell matches.
  - `--type/--instrument`: 0 members.
  - novelty.py crashes on the S3 URL with a urlparse IPv6 error, a tool bug. A grep of `datasets/`, `attempts/dataset_status.tsv` and `pipeline/candidates.tsv` for `pulse-transit-time` finds only this candidate.
- **Precedent:** the rejected EARH 24-bit ABR (a PCM clone) is not among the Strict v2 neighbours.
- **Minor note, no action needed:** the card title says "Raw Signed ADC Counts", but the manifest and README correctly describe the offset/unsigned code space.
