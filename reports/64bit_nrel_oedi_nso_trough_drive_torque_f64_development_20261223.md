# NREL Nevada Solar One trough drive torque float64 development

## Outcome

Accepted `nrel_oedi_nso_trough_drive_torque_f64` from NREL's Nevada Solar One (NSO) wind and structural loads campaign (OEDI submission 5938).

The single primary series is `r1_do_torque_knm_f64`. It is the drive torque moment M_y (kN·m) of parabolic-trough row 1, measured at the drive (DO) location by a field-calibrated strain-gage full torque bridge on the drive-shaft hub south of the actuator, at 20 Hz. It is the first structural wind-load measurement on a concentrating-solar collector in the corpus. Load and force-transducer time series already exist (for example the NREL MOIS Azura mooring load cell f64 and a robot handle force/torque f64), so the novelty is a new quantity, not a new modality.

## Source and rights

- Source: public anonymous S3 bucket `oedi-data-lake`, prefix `NSO/loads_20Hz/`. The prefix holds 150 Hive-partitioned daily parquet keys (23.4 GB), written by parquet-cpp-arrow 11.0.0.
- DOI: 10.25984/2001061. Documentation: openEDI `NSO.md`. Data descriptor: Egerer et al., *Sci Data* 11, 98 (2024). Table 6 lists `RZ_DO_Torque`, M_y, "Torque moment at DO", unit kN m.
- License: CC BY 4.0. The data.gov catalog entry for the dataset is published by NREL and lists `https://creativecommons.org/licenses/by/4.0/`. Its distributions include the `oedi-data-lake` `NSO/` S3 viewer, so the grant covers the exact objects. The Sci Data article is also CC BY 4.0.
- Pinning: all 45 objects are pinned by key, size and S3 ETag against the live listing, and by footer length, chunk offset and length, row count, and the writer's null_count/min/max statistics (`days.tsv`). Chunk and footer SHA-256 are recorded at download time.

## Shape and conversion

- **Natural record:** one complete 00h-to-00h UTC `Loads_20Hz` parquet file. The sample is that day's `R1_DO_Torque` column.
- **Day selection:** content-blind. Of the 150 keys, 135 are complete days; the recipe takes every third in chronological order, starting with the first, which gives 45 days from 2022-11-20 to 2023-06-09.
- **Download:** two HTTP range requests per object, each required to return 206 with the exact length: the footer, and the R1_DO_Torque column chunk (2.18–3.01 MB). That is 117,127,551 bytes on disk out of 7.52 GB of pinned objects.
- **Conversion:** a pure-stdlib Parquet reader (thrift compact, snappy, RLE/bit-packed hybrid, PLAIN dictionary page and RLE_DICTIONARY data pages) decodes per-row doubles or nulls.
  - Nulls (10–5,763 per day) are dropped; there are 0 NaN, and infinite values are fatal.
  - Stored order is kept.
  - The stored IEEE-754 binary64 bit patterns are written little-endian unchanged.
- **Values:** NREL rounded them to an exact 0.001 kN·m lattice. Both +0.0 and −0.0 are kept as stored.

## Accepted output

| Field | Value |
|---|---|
| Primary samples | 45 |
| Primary values | 77,618,512 |
| Primary bytes | 620,948,096 |
| Minimum sample | 1,659,362 values (2023-01-11, a short-row 1,659,384-row file) |
| Median sample | 1,726,588 values |
| Maximum sample | 1,727,991 values |
| Value range | −9.050 to +8.783 kN·m |
| Distinct values per day | 1,074 (2023-01-14) to 13,819 (2023-04-18) |
| Nulls dropped per day | 10–5,763 (runs of 1–9 samples, ≤ 0.33 % of rows) |
| Aggregate SHA-256 (day order) | `4e92d066d29ecc73abfb4fa73fff02c88747855b3ec88725640b78fc48aa0972` |

Strict v2 verdict: **STRONG**.
- best_bf 10.22, top operation `zl.range_pack`, gap −0.03 %.
- Nearest family: `cloudnet_warsaw_halo_stare_doppler_velocity_intensity_f64`, at fdist 0.4635, d_bf 0.45 and c_top3 0.47.
- The redundant, sibling-clone, fill and interleave lists are all empty.

Documentation nit: the README's "each day has 2,000–5,500 distinct values" understates the real spread (1,074–13,819). Its "140–220 MB" file-size range is loose too: the pinned objects are 125–202 MB. Every scope and size claim in the manifest and README is correct.

## Judge checks

- **Gate:** `gate.py` passed with no warnings, and its totals match the manifest exactly.
- **verify.sh:** ran it myself; exit 0 (45 samples, 77,618,512 values, 620,948,096 bytes). `build.sh` uses only local tails and chunks.
- **Day selection:** re-derived from the saved S3 listing (150 keys, untruncated, 135 complete days). Every third complete day equals the pinned 45.
- **Independent decode:** wrote my own page walker on the accepted recipe's `minipq.py` snappy, thrift and RLE primitives, not the builder's `nso_pq.py`. It reproduced 2023-01-01 and 2023-04-18 byte for byte.
- **Bytes:** decoded 5 samples with `struct`.
  - 100 % of values sit on the exact 0.001 lattice; 0.7–1.0 % are float32-exact (honest native f64, not widened).
  - Mode share is ≤ 0.81 % and consecutive-repeat share 1.4–1.6 %.
  - Hourly means follow the diurnal tracking tilt.
  - The lattice is densely occupied and calibration is consistent across days.
  - Null runs are 1–9 samples long.
- **Rights:** read the saved data.gov HTML (CC BY 4.0, NREL publisher, DOI, NSO/ S3 distribution). Read Sci Data Table 6 for column semantics and units, and the article's CC BY 4.0 statement.
- **Novelty:** `novelty.py` crashes on an existing corpus URL under Python 3.14. I ran it through a `/tmp` wrapper that catches the ValueError.
  - No NSO, trough or torque-bridge matches in recipes, the registry, the ledger or downstream.
  - The type, instrument and archive queries return 0/0/0.
  - Labeled new_quantity: other load and force-transducer families exist.
