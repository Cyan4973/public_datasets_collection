# PVDAQ Simon Solar Farm combiner STRING 01 DC current float64 development

## Outcome

Accepted `oedi_pvdaq_simon_solar_string_dc_current_f64` after one repair cycle.

The repair made two changes:
- It added a `dominant_dead_days` rejection rule, identical in build and verify. This removed two partially dead combiner records.
- It corrected every realized statistic in the README and manifest. The documentation no longer describes zeros as night-only telemetry, and it names the plant-wide outage days and the dead combiner stretches.

This is the first PV-plant SCADA electrical telemetry family in the corpus. There is no comparable family at any width, locally or downstream. The nearest Strict v2 neighbour is `tr_ood:ground_irradiance_f64`.

## Source and rights

- Source: NREL PVDAQ, DOE 2023 Solar Data Prize, system 9069 "Simon Solar Farm":
  - 38,687 kW DC, fixed tilt 20°, multi-Si, 19 modules per string, Social Circle GA;
  - hosted on the anonymous OEDI S3 data lake under `pvdaq/2023-solar-data-prize/9069_OEDI/`.
- Pinned objects:
  - 104 `Combiner DC Input_<II.CC>.01_DC CURRENT STRING 01 (A).csv` files, every other one in sorted key order out of 207;
  - plus `9069_system_metadata.json`;
  - 105 objects, 552,241,618 bytes, all single-part MD5 ETags uploaded 2024-01-02, with sizes and ETags in `sources.tsv`.
- License: CC BY 4.0.
  - The JSON-LD of OEDI submission 4568 ("Photovoltaic Data Acquisition (PVDAQ) Public Datasets", DOI 10.25984/1846021) declares `"license": "https://creativecommons.org/licenses/by/4.0/"`.
  - That submission lists the `pvdaq/2023-solar-data-prize/` prefix as one of its DataDownloads.
  - `openEDI/documentation/pvdaq.md` states that all PVDAQ and Solar Data Prize data are covered under that DOI.
- No personal data. The metadata is plant-level only, with no owner or contact fields.

## Shape and conversion

- **Natural record:** one combiner's complete STRING 01 channel CSV (`measured_on,<metric key>`), at a 15-minute cadence from 2016-02-17 18:15 to 2022-08-01 00:00.
- **Metadata:** the Metrics entry for each channel gives units `A`, `calc_scale` 1.0, `calc_offset` 0.0 and aggregation `sample`.
- **Conversion:** `float(text)` is packed as `<d`, with rows in file order and no rounding, scaling or resampling.
- **Missing values:** rows with empty, non-numeric or NaN/inf cells would be dropped, never filled. None occurred.
- **Why float64:** the source text is historian float64.
  - About 90% of non-zero values are exact 2-decimal doubles.
  - 9.76% are computed doubles 1-29 ulp off the nearest 2-decimal double (92.85% at 1-3 ulp).
  - Only 3.95% are float32-exact.
  - Neither centi-amp integer codes nor float32 are lossless, so float64 is the native width.
- **Excluded channels:**
  - Other string positions (02-13) are sibling clones.
  - Combiner DC Output and Inverter DC Input are sums at a different scale.
  - Power, irradiance, environment and meter channels are different quantities.
- **Record rejection rules** (whole record):
  - top value share >= 0.80;
  - non-zero share < 0.20;
  - fewer than 100 distinct values;
  - non-zero runs of >= 96 rows covering > 10% of values;
  - non-monotonic timestamps;
  - fewer than 1,000 values;
  - `dead_day_share > 0.30`: the share of values in calendar days that have >= 48 rows, all exactly 0.0.
- **Zeros are kept as published.** Most are nights, but the source also writes 0.0 for plant-wide outages and for dead or disconnected stretches, which cannot be told apart from a real 0 A reading.

## Accepted output

| Item | Value |
|---|---|
| CSVs downloaded | 104 |
| Records rejected | 2, both `dominant_dead_days`: 14.06 (0.386) and 16.06 (0.606) |
| Primary samples | 102, covering all 30 combiner groups |
| Primary values | 20,530,980 |
| Primary bytes | 164,247,840 |
| Values per sample | 201,056-202,494 (median 201,306) |
| Cells dropped | 0 |
| Zero share per sample | 0.139-0.671 (median 0.512); 49.1% of all values |
| Values in whole all-zero days | 9.58% of all values; per sample 0.0067-0.278 (median 0.036) |
| Plant-wide all-zero days | 14 |
| Stale-hold share | 0-0.043 (median 0.006) |
| Distinct values per sample | 1,728-2,083 (median 1,801) |
| Per-sample maximum | 17.77-23.4 A; minimum 0.0 everywhere |
| Aggregate SHA-256 (sample bytes, sorted file order) | `30ce60e387853eecd5b9dd803c2d6bd332fe94a7f904aa6b6e3a0f390efd653b` |
| Strict v2 | STRONG: best_bf 14.03, top op `zl.tokenize_numeric_sorted`, gap_pct 7.05, nearest fdist 0.478 (`tr_ood:ground_irradiance_f64`); redundant, sibling, fill and interleave lists empty |

The 14 plant-wide all-zero days are 2018-07-29..08-01, 2019-01-28..02-02, 2019-11-21 and 2022-05-20..22.

## Judge checks

- **Mechanics:** `gate.py` passes with no warnings. Manifest totals match the index and the files on disk.
- **Reproducibility:**
  - `verify.sh` passes when I run it (102 samples, nonzero_f32_exact 0.0395, long_repr 0.0976).
  - build.py and verify.py do no network I/O.
  - verify re-parses with `csv`/`datetime`, groups days with `date()`, re-derives the bytes exactly and rechecks `dead_day_share` per index row.
- **Bytes:**
  - I recomputed every README/manifest statistic from all 102 samples with `struct`, and all match.
  - I recomputed the ulp histogram of the off-grid values: {1, 2, 3, 4, 7, 13, 14, 29} ulp, largest absolute error 1.8e-15.
  - From the CSV timestamps, I confirmed the 14 plant-wide all-zero days exactly, as well as the cited dead stretches. 2016-07 and 2021-10 also have many dark combiners; the README gives its list as examples, not exhaustively.
  - The minute lattice is uniform (00/15/30/45).
  - Same-group neighbours are not near-duplicates: joint lzma gain is 2.1-2.6% and aligned non-zero equality is at most 1.6%.
- **Rights:** I fetched the OEDI 4568 page myself and confirmed the CC BY 4.0 JSON-LD and the `pvdaq/2023-solar-data-prize/` DataDownload. I also confirmed the DOI coverage line in pvdaq.md.
- **Novelty:**
  - I ran `novelty.py` through a tolerant wrapper in /tmp, because the tool crashes on a malformed corpus URL.
  - No PVDAQ matches turned up in recipes, the registry or downstream. The same host matches only unrelated simulated OEDI submissions.
  - The type, instrument and archive queries each return 0.
  - The vocabulary has no PV-plant electrical telemetry.
  - Downstream 64-bit families (household `power_global_intensity`, battery `cell_current`, `ground_irradiance`) are different quantities, and Strict v2 flagged none of them.
- **Homogeneity:** one plant, one channel position, unit A, a 15-minute cadence and a 0.01 A lattice with the same artifact process throughout.
- **Open points accepted:**
  - All samples share one plant's weather, so they are moderately correlated. The low joint-compression gain shows they are still distinct.
  - Outage zeros (9.58%) are kept as published and documented, and every kept record is under the 0.30 dead-day threshold.
