# CEEW Mathura/Bareilly smart-meter 3-minute energy uint8 development

## Outcome

Accepted `dataverse_ceew_up_smart_meter_3min_energy_wh_u8`. It holds the whole-house active energy that one household smart meter recorded in each 3-minute interval, stored as exact integer watt-hours in uint8. The data comes from the CEEW study "What Smart Meters Can Tell Us", which covered urban households in Mathura (meters MHxx) and Bareilly (meters BRxx), Uttar Pradesh, India.

There is one homogeneous primary series, `ceew_meter_interval_energy_wh_u8`. Household energy load is already a known modality locally: the UCI household-power sub-metering series is u8 Wh per minute from three sub-circuits of one French house, and London LCL is u16 half-hourly Wh. This family is new content in that modality: whole-house 3-minute energy from 82 Indian households, with real supply-outage zero runs.

## Source and rights

- Source: Harvard Dataverse doi:10.7910/DVN/GOCHJH, version 2.0, RELEASED 2021-11-22. Authors: Agrawal, Mani, Jain and Ganesan (CEEW).
- Files: six per-district-year 3-minute CSVs, 1,043,454,908 bytes in total, each pinned to its Dataverse size and MD5 in `sources.tsv`:
  - 5425325 Bareilly 2019: an ingested `.tab`, fetched with `?format=original` (142,557,800 B)
  - 5425310 Bareilly 2020 (323,383,946 B)
  - 5425314 Bareilly 2021 (192,682,564 B)
  - 5425311 Mathura 2019 (175,494,264 B)
  - 5425313 Mathura 2020 (182,625,294 B)
  - 5425312 Mathura 2021: an ingested `.tab`, fetched with `?format=original` (26,711,040 B)
- License: CC0 1.0. In the Dataverse `latestVersion.license`, name is 'CC0 1.0' and rightsIdentifier is 'CC0-1.0' (SPDX). termsOfUse and termsOfAccess are null, fileAccessRequest is false, and every file has restricted=false. `download.sh` re-checks the version, license, labels, sizes and MD5s on every run.
- Privacy: meters are identified only by anonymised codes, with no names, addresses or coordinates.

## Shape and conversion

- Natural record: one meter's contiguous block in one publisher district-year file (a meter-year), in stored row order. Gaps from outages or lost communication are kept as they are: no fill, no resampling.
- Conversion: `t_kWh` is a decimal with at most 3 places, so `t_kWh × 1000` is an exact integer Wh. This is a pure unit scaling onto the native lattice, reversible as v/1000. Any value off the 0.001 kWh lattice is fatal.
- Columns used: only `t_kWh`. Voltage, current, frequency, the meter code and the daily Aggregated files are not emitted.
- Whole-sample exclusions, never trimmed or clipped, applied in this order:
  1. empty
  2. any negative value
  3. any value above 255 Wh
  4. fewer than 1,000 values
  5. one value holding 80% or more of the values
- Structural checks, all fatal: exact header, 6 fields per row, meter code matching the district, each meter in exactly one contiguous block per file, timestamps never decreasing.
- Realized data quality: 0 missing rows, 0 duplicate timestamps.

## Accepted output

- Meter-years parsed: 241, from 84 distinct meters (46 Bareilly, 38 Mathura).
- Excluded meter-years: 25, totalling 2,951,750 values (13.8%):
  - 21 had a value above 255 Wh. Their maxima were 259 to 300 Wh, so these are the heaviest, mostly AC-using homes.
  - 3 were dominated by zeros, at 83% to 99.95%.
  - 1 had only 480 values.
- Primary samples: 216, from 82 distinct meters (58 with 3 years, 18 with 2, 6 with 1).

Kept samples per file:

| file | samples | values |
|---|---|---|
| Bareilly 2019 | 44 | 2,783,955 |
| Bareilly 2020 | 38 | 5,450,400 |
| Bareilly 2021 | 30 | 2,945,280 |
| Mathura 2019 | 35 | 3,279,524 |
| Mathura 2020 | 34 | 3,432,960 |
| Mathura 2021 | 35 | 550,560 |

- Primary values and bytes: 18,442,679 (uint8).
- Sample length: minimum 6,240, median 83,323.5 (by gate.py), maximum 172,800 values.
- Per-sample maximum: 6 to 251 Wh. Global zero share: 15.7%. 244 distinct values.
- Realized time coverage: 2019-05-01 to 2021-10-31.
- Aggregate SHA-256 over the samples, concatenated in index order: `48f5f1dc87e8fed1b46b6ec3dae759b4398b00ed40c391b868fda42167abee7c`.

Known caveats:

- **Selection bias.** The >255 Wh rule leaves a low-to-medium-load population. The README documents this.
- **Extraction ratio.** 18.4 MB comes from 1.04 GB of CSV. No leaner official source exists.
- **Low-load sample.** `mathura_2021_MH28` has a maximum of only 6 Wh.
- **Long outage.** `bareilly_2020_BR09` contains a 65,616-value zero run (38% of the sample), but stays under the 80% dominance rule.
- **Doc nit.** The manifest description says "May 2019 to early 2021", and the README table says "Bareilly 2019 (Jul–Dec)" and "Bareilly 2021 (Jan–Mar)". The realized data runs from 2019-05-09 for Bareilly 2019 (BR52) and to 2021-10-31 for Bareilly 2021, where 25 of 38 blocks end in October. The docs understate the coverage; they do not overclaim it.

## Judge checks

- **gate.py:** re-run, PASS with no warnings.
- **verify.sh:** run myself, pass in 34.5 s. It re-derives every byte with an independent byte-level parser and integer-only conversion, and re-checks the exclusions, the index min/max, the sha256s and the manifest counts.
- **build.sh:** uses local files only.
- **Bytes:** I read all 216 samples with stdlib Python and checked lengths, maxima, zero and mode shares, entropy (1.08 to 6.58 bits, median 4.48) and longest zero runs. Excerpts show appliance plateaus and step changes. No 4 KB window is shared between samples.
- **Raw CSVs:** Mathura 2021 and Bareilly 2021 were parsed directly. More than 99.99% of steps are exactly 3 minutes, and the other gaps are whole days. The ratio t_kWh/(V·I·0.05 h) has median 0.74 and 0.92, consistent with active energy against apparent power. Zeros split into outage rows (V=0) and idle rows (V>0).
- **Rights:** read from the downloaded dataset.json and from a live Dataverse API fetch. Both show CC0 1.0, no terms of use, and no restricted files.
- **Novelty:** `novelty.py` with the file URL and the terms ceew, mathura, bareilly and GOCHJH returned no matches anywhere. The type, instrument and archive keys each have 0 members. Strict v2 gave verdict OK: nearest family `tr_train:pv_cell_el_nir_u8` at fdist 0.341, d_bf 0.10, c_top3 0.14, with gap_pct -0.71. There were no redundant, sibling, fill or interleave flags.
