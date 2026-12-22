# Petrobras 3W real-well subsea TPT pressure float32 development

## Outcome

Accepted `petrobras_3w_v111_real_well_tpt_pressure_pa_f32`. It holds one float32 time series per real offshore-well instance of the Petrobras 3W dataset 1.1.1. The quantity is the subsea Christmas-tree pressure at the temperature-and-pressure transducer (`P-TPT`, Pa), sampled at 1 Hz and exported from the operator's plant historian.

This is the corpus's first oil-well production-pressure family. Industrial process sensor series already exist (HAI ICS process tags f32, UCI hydraulic f32, TEP simulation f64), so it is labelled `new_source`. Strict v2 measures it as STRONG:
- best_bf 38.2 against a production-model geomean of 23.9 (gap -16.9%)
- nearest family `nd:appl_pressmmhg` at fdist 0.345, d_bf 0.76
- no clones

Acceptance came after one repair cycle. The first build kept 961 instances, 3 of which were same-well sub-windows re-exported with identical values. The repair added a same-well overlap rule that removes them.

## Source and rights

- Source: GitHub `petrobras/3W`, tag `v1.22.3`, which peels to commit `d0c412a39809f620a7eb268153f2c89bb537c807`. `dataset/dataset.ini` there declares `DATASET = 1.1.1` and `P-TPT = Pressure at the TPT [Pa]`.
- Files: all 1,019 real instances `dataset/<class>/WELL-NNNNN_<YYYYMMDDhhmmss>.csv`, 1,672,272,046 bytes in total. Each is pinned by byte size and git blob SHA-1 from the commit tree, and its exact 10-column header is checked. `SIMULATED_*` and `DRAWN_*` instances are not fetched.
- License: CC BY 4.0 for the dataset data files. `README.md` line 81 at the pinned commit reads: "all 3W dataset data files (CSV files in the subdirectories of the dataset directory) are licensed under the Creative Commons Attribution 4.0 International License". `dataset/README.md` repeats the grant and `dataset/LICENSE-CC-BY` carries the legal text. All three are SHA-256 pinned by `download.sh`.
- Citation: Vargas et al. (2019), J. Petrol. Sci. Eng. 181, 106223.
- Wells are anonymized by the publisher. There is no personal data.

## Shape and conversion

- Natural record: one 3W instance CSV, i.e. one observation window of one well. The `P-TPT` column is located by header name and checked to follow `P-PDG`.
- Conversion: each `%.6e` token is rounded once to IEEE binary32 and written little-endian in row (1 Hz) order. An instance is kept only if every float32 prints back to the identical token. At 4e6-2.2e7 Pa every 7-significant-digit token is a whole number of pascals and exact in float32, so all values are integral. This is the published decimal-float representation, not a widened code.
- Exclusions, each of a whole instance:
  - any empty cell (41)
  - a single constant value from shut-in (17)
  - `overlap_duplicate` (3): taken in descending row count, an instance is excluded when more than 50% of its distinct timestamps are already covered by kept instances of the same well. The 3 removed are `dataset/1/WELL-00006_20170731220432.csv` (80,096 rows), `dataset/5/WELL-00017_20140319020130.csv` (32,311 rows) and `dataset/4/WELL-00002_20140126160008.csv` (7,193 rows).
- No rows are trimmed or imputed.
- Residual partial overlaps of 12,843 s (<0.1%) are kept by design.

## Accepted output

- Source instances: 1,019
- Kept: 958 (class 0: 569, 1: 4, 2: 9, 3: 28, 4: 331, 5: 7, 6: 6, 7: 4), from 16 wells
- Primary values: 13,292,838
- Primary bytes: 53,171,352
- Sample length: min 2,478, median 17,692, max 115,143 values
- Stored range: 4,152,668 to 21,525,590 Pa
- Distinct values per sample: 112 to 50,451 (median 2,027)
- Median fraction of held steps: 8.5%

## Judge checks

- `gate.py`: PASS. The integral-float warning is answered above.
- `bash verify.sh`: OK (59 s). Status counts match the audit: kept 958, missing_value 41, constant 17, overlap_duplicate 3.
- All 958 samples decoded with `struct`. Every value is finite, positive and integral. Index min/max equal the stored f32 values. `float_format` is ieee754 in the manifest and the index. Biased exponents are 149-151.
- Independent timestamp parse of the source CSVs: every kept sample steps exactly 1 s and runs in order. The remaining same-well overlaps total 12,843 s. The largest is 9,034 s, 19.4% of the shorter sample, which matches the README.
- 375,068 values from 25 random samples are Decimal-exact against the CSV tokens.
- Cross-sample identical-window scan: 0.68% of informative 256-value windows are shared. They are fixed-slope historian interpolation ramps from periodic processes (the WELL-00006 class-7 instance self-repeats 19% of its 64-value windows), not duplicated records. No two samples have identical contents.
- Rights text read from the pinned meta files. No credentials in any script.
- Novelty: a manual grep (the `novelty.py --url` IPv6 parse bug persists) and `--terms`/`--type`/`--instrument`/`--archive` find no prior petrobras, 3W or oil-well pressure family locally or downstream.
- Strict v2 (driver, 958-sample output): STRONG, gap -16.9%. Redundant series, sibling clones, fill warnings and interleave warnings are all empty.
- Documentation note: the README's Strict v2 paragraph quotes the pre-repair 961-sample run (fdist 0.338, gap -24.7%), labelled as such. The post-repair driver run gives fdist 0.345, gap -16.9%, with the same STRONG verdict.
