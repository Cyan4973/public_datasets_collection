# IRS SOI Form 990 extract total revenue and total assets int64 development

## Outcome

Accepted `irs_soi_eo_extract990_total_revenue_assets_usd_i64`. It covers every IRS Statistics of Income *Annual Extract of Tax-Exempt Organization Financial Data* for full Form 990 filers, for returns filed in calendar years 2012-2025.

This is the corpus's first IRS SOI and first nonprofit-sector source. The int64 whole-USD modality already exists (SEC FSD, 13F, Form D, BLS QCEW), so the novelty is `new_source`, not a new modality. Strict v2 rates it OK. Both series have nearest family `sec_fsd_usd_stockholders_equity_i64`, at fdist 0.27 (revenue) and 0.36 (assets). The production model gap is -7.85% and -3.08%.

## Source and rights

- Source: https://www.irs.gov/statistics/soi-tax-stats-annual-extract-of-tax-exempt-organization-financial-data
- Files: `irs.gov/pub/irs-soi/{12..17}eofinextract990.zip` and `{18..25}eoextract990.zip`. That is 14 zips totalling 690,585,143 bytes, each pinned by size, single member name, member CRC-32 and sizes, and sha256 in `resources.tsv`. The 990-EZ and 990-PF extracts are excluded.
- License: US Government work (17 U.S.C. 105). The IRS.gov *Use of content* page says: "Content on this website that was created or maintained by federal employees in the course of their duties is not subject to copyright and may be freely copied. Credit is requested." `download.sh` re-checks that sentence and fails if it is gone.
- Safety: rows are organization-level returns, which are public under 26 U.S.C. 6104. EINs and all text columns are read only to locate fields and are never written.

## Shape and conversion

- Natural record: one annual Form 990 extract file per column. Each file holds all full-990 returns the IRS processed in that calendar year, one row per return, kept in published order.
- 2012-2017 members are single-space-separated `.dat` files. They are split on one space byte so that the empty trailing fields in 2014 keep their slot. 2012 uses an older 62-column layout; 2013-2017 have 245-246 columns.
- 2018-2025 members are comma CSV, parsed with `csv.reader`. The BOM is stripped, and quoted fields occur in 2020.
- Columns are located by lower-cased header name.
- Decimal integer text is parsed exactly into signed int64 and written little-endian.
- Missing-value policy:
  - Any field-count mismatch is fatal.
  - Blank cells are dropped and counted: 4 per column in 2022, with a 1% cap.
  - Any non-integer token is fatal, with one bounded exception. A truncated spreadsheet exponent (`d.dddE+dd`) is dropped, never rounded, and capped at 2 per column per file. It occurs exactly once in `totassetsend` in each of 2021-2025 (`1.00652E+11` .. `1.13535E+11`, the largest filer), so 5 cells are dropped. As a result, the 2021-2025 asset maxima understate the true top filer.

## Accepted output

| series | samples | values | bytes | negatives | >= 2^31 | >= 2^32 | min | max |
|---|---|---|---|---|---|---|---|---|
| `eo990_total_revenue_usd_i64` | 14 | 4,394,530 | 35,156,240 | 20,181 (0.46%) | 2,013 | 713 | -714,218,363 | 82,490,440,881 |
| `eo990_total_assets_eoy_usd_i64` | 14 | 4,394,525 | 35,156,200 | 5,823 (0.13%) | 5,230 | 2,225 | -413,742,609 | 90,967,341,073 |

- Total: 28 samples, 8,789,055 values, 70,312,440 bytes.
- Sample size: 273,971 (2020) to 364,125 (2025) values; median 305,962.
- Diversity: 250k-336k distinct values per sample; the top value (0) fills at most 1.2%.
- Exact dollars: only 0.24-0.59% of nonzero values are multiples of 1000.
- Every annual file has values ≥ 2^32 in both columns.

## Judge checks

- `gate.py`: PASS with no warnings. I re-ran `verify.sh` myself: exit 0, all 28 samples re-derived byte-exact by the independent parser against the sha256-pinned zips.
- `build.sh` uses only local zips. The scripts contain no network I/O and no credentials. The driver ran the current `download.sh`: its log shows 14/14 zips, copyright notice OK, and 14 links listed with 14 pinned.
- Bytes (stdlib `struct`, `<q`), years 2012, 2018 and 2025:
  - Lognormal tail from 1e0 to 1e10, with its mode at 1e5-1e6 (consistent with the full-990 filing threshold).
  - Uniform last digits.
  - Consecutive-equal values under 0.12%.
  - Duplicate (revenue, assets) pairs: 0.01-0.07% within a file and 0.02-0.05% across adjacent years, so the annual files are distinct return sets.
- Source cross-check:
  - The first 2012 row in the raw `.dat` (totrevenue 384423, totassetsend 636792) equals the first sample values.
  - 2012 header positions confirmed: `totrevenue` follows `miscrevtot11e` and `totassetsend` follows `totfuncexpns`.
  - A full scan of the raw 2021 CSV found exponent tokens only on cells of 12 or more digits, across several columns. This confirms the spreadsheet-export artifact, and that `totrevenue` (max 8.2e10) is unaffected.
- Rights: I read the copyright notice in the downloaded `irs_use_of_content.html`. The SOI landing page carries no data-specific restrictions.
- Novelty:
  - No IRS, Form 990 or SOI hits in `datasets/`, `staging/`, the registry, the ledger, or downstream 64-bit families.
  - `novelty.py --type/--instrument/--archive` each return 0.
  - `novelty.py --url` crashes on the malformed URL `https://www.exomol.com${links[0]}` in the accepted `exomol_trans_einstein_a_f32` recipe. This is a tool bug unrelated to this candidate.
- Strict v2 (driver): OK. No redundant series and no sibling clones (revenue and assets are not clones of each other). No fill or interleave warnings.
- Minor, cosmetic: the manifest `representation_notes` still quote probe maxima (3.1e10 and 7.4e10), and the README says "No blank target cell was seen in the probed heads". The realized figures are stated correctly elsewhere in both files.
