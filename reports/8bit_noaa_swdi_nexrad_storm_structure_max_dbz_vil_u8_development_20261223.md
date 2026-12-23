# NOAA SWDI NEXRAD Storm Structure cell maximum reflectivity uint8 development

## Outcome

Accepted `noaa_swdi_nexrad_storm_structure_max_dbz_vil_u8` after two repair cycles.

The family collects the WSR-88D ORPG Storm Cell Identification and Tracking (SCIT) cell maximum reflectivity, `MAX_REFLECT`. One value is kept per distinct storm-cell detection. Each sample is the full calendar-year detection stream of one radar, in stored order.

This material is distinct from the accepted radar rasters, `noaa_nexrad_level3_nids_radials_u8` (N0Q radial bins) and `sevir_vil_storm_events_u8`. Those hold gridded or polar fields. This family holds per-cell algorithm attributes as an event stream.

The dataset_id still contains `_vil_`. The cell VIL column was dropped in repair 1 because Strict v2 measured it as a clone of `knmi_uurgeg_hourly_visibility_vv_code_u8`. Only MAX_REFLECT is emitted, and the README documents this.

Repair history:
1. VIL dropped. 2024 replaced by 2020 and 2023: the 2024 export lists cells within a scan with no sort key, while every other probed year lists them in ascending MAX_REFLECT. The within-scan order invariant is now enforced.
2. The 2020 alias ID KJUA (a relabelled copy of TJUA rows) is excluded. Exact duplicate rows within a scan are dropped. SHA-256 pins were added.

## Source and rights

- Source: NOAA NCEI Severe Weather Data Inventory (SWDI, C00773), database-csv v2 export of the NEXRAD Level-III Storm Structure product.

| file | bytes | SHA-256 | in-file write stamp |
|---|---|---|---|
| `structure-2016.csv.gz` | 780,181,608 | `594cfc27237eb0e1f2075472d9fdb63f31d3331951bd082f0561ab5c61fe4bef` | Sun Jan 15 02:50:00 EST 2017 |
| `structure-2020.csv.gz` | 889,868,187 | `bd68914f8c69f87ac8401a10fcc9818f7a0cb690ba298d933e1b1864077d8ad3` | Fri Jan 15 02:56:35 EST 2021 |
| `structure-2023.csv.gz` | 896,699,497 | `3c013f9878b63a3a122365964f400bd6537255e6bd2d52053d348b179027aad3` | Mon Jan 15 08:54:20 EST 2024 |

- License: NOAA/NCEI federal work, public domain under 17 U.S.C. 105 (`LicenseRef-NOAA-Public-Data`). The C00773 ISO record's Use Constraints are "Cite dataset when used as a source" plus accuracy disclaimers. They set no access or redistribution restriction. The citation is preserved.
- NCEI labels the files "experimental data". The values are machine algorithm attributes.

## Shape and conversion

- Natural record: one WSR-88D radar (`WSR_ID`) for one calendar year.
- Sample content: every kept Storm Structure detection, in stored order. The file is globally sorted by ZTIME. Within each volume scan, the export lists cells in non-decreasing MAX_REFLECT order, so a sample is a sequence of short ascending runs, one per scan.
- Nothing is sorted locally. Build and verify both assert the within-scan invariant, with 0 violations.
- Conversion: the decimal integer token `MAX_REFLECT` (dBZ) is written as one uint8.
- Row policy, shared by build and verify:
  - Drop rows without exactly 12 fields.
  - Drop rows with a malformed or out-of-year ZTIME.
  - Drop non-WSR-88D IDs. The kept set is `^[KP][A-Z]{3}$` plus TJUA; 412 truncated IDs in 2016 are dropped.
  - Drop the alias KJUA: 12,300 rows in 2020.
  - Drop rows whose VIL or MAX_REFLECT is not an integer from 0 to 255.
  - Drop exact full-row duplicates within one (WSR_ID, ZTIME) scan: 23,830 in 2016, 62,128 in 2020, 128,779 in 2023.
  - Keep only radar-years with at least 1,000 detections. All radar-years qualified.

## Accepted output

- Series: `max_reflect_dbz_u8`, uint8, little-endian, one value per detection.
- Primary samples: 474 (156 for 2016, 159 for 2020, 159 for 2023).
- Primary values and bytes: 109,356,293 (33,325,672 / 37,927,252 / 38,103,369).
- Smallest sample: 7,009 B (2016_PAEC). Median: 213,984 B (gate) or 214,354 B (upper median). Largest: 690,813 B (2023_KAMX).
- Values: 0-95 dBZ, 92 distinct, bell-shaped around 45 dBZ (99.9% in 32-70).
- Aggregate SHA-256 of the samples concatenated in sorted path order: `a47fc928453ecefabe3c0b6727bf73c6f7c5919eee956185200c3e0ffd53fa1f`
- Strict v2: STRONG. Best depth-3 ratio 2.569 (`zl.delta_int`), gap_pct -1.95. Nearest family `tr_ood:ena_fastq_phred_u8` at fdist 0.4508. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **Verify:** I ran `verify.sh` myself: exit 0. All 474 samples were re-derived byte for byte by the independent text-mode parser, and the per-year drop and pair counts match build.
- **Download:** the log shows `validated` SHA-256 lines equal to the manifest pins for all three files. build.sh reads only local gzips. No credentials appear in any script.
- **Bytes:** stdlib histograms over all samples:
  - Per-sample mean 40.5-50.9.
  - Mode share at most 10.8%.
  - Lag-1 equality 0.15-0.48.
  - No duplicate SHA-256.
  - The head of 2023_KMLB matches the raw MAX_REFLECT column exactly, with visible ascending runs within each scan.
  - Rare tails are source output: 54 values below 20 dBZ, 773 at the 95 dBZ ceiling, and an anomalous KIWA 2020 sample (8% at 76 dBZ or more), documented in the README.
- **Alias and duplicate scan:** I scanned all three years for identical row bodies at the same ZTIME under different WSR_IDs. The only alias is KJUA/TJUA in 2020, which is excluded. Consecutive whole-scan repeats are about 0.02% of scans, which is negligible. The files have 0 global ZTIME inversions.
- **Rights:** I opened the C00773 ISO landing page. It covers the "Storm Cells from NEXRAD (Level-III Storm Structure Product)" layer, and its only use constraint is citation.
- **Novelty:** `novelty.py --terms` and `--type/--instrument/--archive` found no existing nx3 or storm-cell family, locally or downstream. `--url` crashes on an unrelated malformed corpus URL (an IPv6 parse error in the tool), so the term search, including `database-csv`, stood in for it.
- **Naming wart:** the dataset_id mentions VIL, which is not emitted. This is documented and is not grounds for rejection.
