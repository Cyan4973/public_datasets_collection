# USDA RMA Summary of Business (State/County/Crop with Coverage Level): Liability u32 + Indemnity i32, 1989-2025

The USDA Risk Management Agency (RMA) publishes yearly "Summary of Business"
experience files for the federal crop insurance program. Each `sobcov_YYYY.zip`
holds one pipe-delimited text file. Each row is one
state x county x crop x insurance plan x coverage category x delivery type x
coverage level line, with 28 fields. The layout is identical for 1989-2025 and
documented in `SOB_State_County_Crop_with_Coverage_Level_1989_Forward.pdf`
(5/28/2026).

This recipe emits two primary series, one sample per commodity-year archive
and series, with every row kept in published order:

| series | field | type | notes |
|---|---|---|---|
| `usda_rma_sobcov_county_crop_coverage_liability_usd_u32` | element 21 `Liability Amount ($)` 9(15) | uint32 LE | insured exposure; heavy-tailed, 0 to ~1e8-1e9; ~22-33% exact zeros |
| `usda_rma_sobcov_county_crop_indemnity_usd_i32` | element 27 `Indemnity Amount ($)` S9(15) | int32 LE | loss paid; signed (net reversals), ~50-63% zeros |

Indemnity is a distinct quantity: loss experience rather than insured
exposure, signed, and zero-inflated. It is not a symmetric sibling of
liability. If the Strict v2 gate flags it as redundant or as a sibling clone,
drop it. Premium, subsidy, acreage and count columns are not emitted, because
they are other quantities.

## Source and rights

- Landing page: https://www.rma.usda.gov/tools-reports/summary-of-business/state-county-crop-summary-business
- Files: https://pubfs-rma.fpac.usda.gov/pub/Web_Data_Files/Summary_of_Business/state_county_crop/
- Rights: these are US federal government works, which are public domain
  under 17 U.S.C. 105. They are published on an official .gov site as
  anonymous downloads. There is no separate license sentence; the basis is the
  same as for the accepted `usda_fgis_export_grain_lot_weight_lb_u32`.
- No personal data: rows are county/crop program aggregates.

## Pins and drift policy

- `resources.tsv` pins name, byte size, HTTP Last-Modified and ETag for all 37
  archives (HEAD, 2026-12-21). `checksums.sha256` pins SHA-256 digests.
- RMA republishes the latest commodity years weekly while claims settle (2022
  re-posted 2026-12-07; 2023-2025 re-posted 2026-12-14). It also occasionally
  re-posts old years (1989/2019/2020 on 2025-05-23, 2021 on 2025-11-24).
- `download.sh` runs a HEAD request before each transfer and fails if the size
  changed. A changed Last-Modified with an unchanged size is only a warning; the
  SHA-256 check then decides. SHA-256 drift is fatal. To re-pin, update
  `resources.tsv`, `checksums.sha256` and the manifest totals together on
  purpose. Content is never accepted silently.
- `sobcov_2026.zip` and `sobcov_2027.zip` are in-progress crop years and are
  excluded.

## Scripts

- `download.sh`: resumable curl (`-C -`, stall-bounded) into
  `$DATA_DIR/downloads/<id>/`. It runs semantic checks on every archive: ZIP
  magic, exactly one member named `sobcovYY.txt` (1989-2015) or `sobcov_YYYY.txt` (2016 on), CRC, 28
  fields on every row, Commodity Year equal to the file year, and integer
  liability and indemnity. It then checks SHA-256.
- `build.sh` -> `scripts/build_sobcov.py`: `zipfile` + `str.split('|')`. It
  writes `samples/<id>/<series>/sobcov_YYYY.{u32le,i32le}.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh` -> `scripts/verify_sobcov.py`: an independent re-derivation with
  its own ZIP reader (EOCD, central directory, local header, raw zlib, CRC) and
  one anchored bytes regex for the 28-field row. It compares bytes and index
  fields, rejects degenerate samples, and checks manifest totals and floors.

Missing-value policy: every row is kept, with one exception. From 2011 on,
RMA publishes 1-6 "Not Reported" placeholder lines per year (nursery, clams,
All Other Crops, 0 acres). On these lines Liability and Total Premium are blank
and Indemnity is 0. These 45 rows, out of 4,011,941, are skipped from the
liability series only. They are not zero-filled, because blank is not $0. The
indemnity series keeps them, since their 0 is a real value. Every script
accepts a blank liability only under exactly that condition, at most 10 per
file; verify.sh also caps the total at 100 and requires none before 2011. Any
other malformed, blank or out-of-range value is fatal. Zeros, and negative
indemnities, are genuine and kept.

Logs: `$DATA_DIR/logs/<id>/{download,build,verify}.latest.log`.

## Scope

37 commodity years (1989-2025). Each sample has 29,743 (1991) to 155,676
(2025) rows. Realized output: liability 4,011,896 values, 16,047,584 bytes;
indemnity 4,011,941 values, 16,047,764 bytes. The liability maximum is
382,133,838 (2021), far below 2^32. Indemnity runs from -140,308 to
132,547,055.
The download is 80,001,729 bytes.
