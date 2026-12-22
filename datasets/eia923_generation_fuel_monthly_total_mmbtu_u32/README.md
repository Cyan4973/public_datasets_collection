# EIA-923 Page 1 monthly total fuel heat input (Tot_MMBtu), uint32

US EIA Form EIA-923 "Power Plant Operations Report", detailed data files,
Schedules 2-5 workbook, sheet **Page 1 Generation and Fuel Data**. Each row is
one plant x reported prime mover x reported fuel type; the twelve
`Tot_MMBtu` columns give the total heat content of fuel consumed for all uses
(electricity plus useful thermal output) in each month, in whole MMBtu.

One sample = one annual final release (data years 2011-2025, 15 samples):
the 12 monthly values of every kept row, row-major in published row order,
little-endian `uint32`.

## Source and license

- Page: <https://www.eia.gov/electricity/data/eia923/>
- Files: `https://www.eia.gov/electricity/data/eia923/archive/xls/f923_<year>.zip`,
  2011-2025, pinned by size and SHA-256 in `sources.tsv`, together with the
  inner `EIA923_Schedules_2_3_4_5*.xlsx` name, CRC32 and size (read from each
  zip's central directory). Total download 317,264,525 bytes.
- License: US Government work, public domain. EIA copyright and reuse page
  (<https://www.eia.gov/about/copyrights_reuse.php>): "U.S. government
  publications are in the public domain and are not subject to copyright
  protection. You may use and/or distribute any of our data, files,
  databases, reports, graphs, charts, and other information products that are
  on our website...". EIA asks for a dated acknowledgment.
- 2008-2010 archives ship only BIFF `.xls` (no stdlib decoder), so they are
  excluded. Pre-2008 f906920 files have a different layout and are also
  excluded. 2025 is the 2025 Final release (Sept 2026).
- EIA's edge returns HTTP 403 for custom User-Agent strings, so `download.sh`
  uses curl's default UA.

## Decode path

1. Outer zip, then the pinned inner xlsx. The inner name varies:
   `_2011_Final_Revision`, `_M_12_<year>_Final_Revision`, `_M_12_<year>_Final`.
2. `xl/workbook.xml` + `xl/_rels/workbook.xml.rels` resolve the sheet named
   "Page 1 Generation and Fuel Data". The code does not assume `sheet1.xml`.
3. Streamed `ElementTree.iterparse` with shared strings. The header row is the
   first row containing `Plant Id`, `Reported Fuel Type Code` and twelve
   `Tot_MMBtu<month>` cells, matched after lowercasing and stripping
   non-alphanumerics. Spelling varies: `Tot_MMBtuJan` (2011, 2013) vs
   `Tot_MMBtu\nJanuary` (2016, 2025). The header is found by text at XML
   row ordinal 4 (2011, 2013) or 5 (other years), logged per year.

## Row policy (fixed, identical across years; the fuel, plant and state filters are value-independent)

- Keep `Reported Fuel Type Code` in
  `ANT BIT LIG SUB RC WC SC SGC DFO RFO JF KER PC WO PG SGP NG BFG OG H2
  AB MSB MSN MSW OBG OBL OBS BLQ LFG SLW TDF WDL WDS`. These fuels are burned on
  site, and their MMBtu is reported quantity x reported heat content. `MSW`
  (legacy combined municipal solid waste code) appears once, in 2014 (plant
  50413); that row is dropped anyway by the placeholder rule below, so no MSW
  values are emitted.
- Drop `SUN WND WAT NUC GEO WH MWH OTH PUR`. Their MMBtu is a non-combustion
  heat-rate equivalent, stored electricity, waste heat, purchased steam or an
  unspecified fuel. Any code outside both lists stops the build, so the policy
  stays explicit.
- Drop `Plant Id` 99999 ("State-Fuel Level Increment", an EIA imputation for
  non-sampled plants, not a facility).
- Drop `Plant State` = PR. In 2025 Puerto Rico moved to a separate sheet; no PR
  rows appear in the main sheet in any of the 15 years (0 dropped), so this rule only pins
  consistency.
- A row with any `.` or blank month cell is dropped whole. These are months
  before a plant entered service or after it retired, and they cluster in
  early months. 277-733 rows per year (all `.` placeholders, never blank) are dropped this way, so every
  kept row contributes exactly 12 months. Zeros are genuine idle months and
  are kept.
- A row with any negative month value is dropped whole (negative heat input
  is a physically impossible reporting adjustment; never clipped or kept).
  Exactly two such rows exist in 2011-2025: 2012 plant 2963 DFO (January
  = -6) and 2023 plant 6264 DFO (May = -435). Both are listed in
  `ingest_stats.json` (`negative_rows`).
- Every remaining kept value must be an exact integer in `[0, 2^32-1]`. A year
  with any non-integer or out-of-range cell would be dropped whole, never
  rounded. No such cells occur in any of the 15 years, so no year is dropped.
- Never read: Quantity (mixed physical units), Elec_Quantity, MMBtuPer_Unit,
  Elec_MMBtu (near-duplicate sibling), Netgen (3-decimal MWh), annual totals.

## Realized build (all 15 years)

| year | kept rows | values | placeholder rows dropped | negative rows dropped |
|------|-----------|--------|--------------------------|-----------------------|
| 2011 | 7,387 | 88,644 | 277 | 0 |
| 2012 | 7,535 | 90,420 | 409 | 1 |
| 2013 | 7,796 | 93,552 | 340 | 0 |
| 2014 | 7,633 | 91,596 | 733 | 0 |
| 2015 | 7,610 | 91,320 | 585 | 0 |
| 2016 | 7,829 | 93,948 | 337 | 0 |
| 2017 | 7,717 | 92,604 | 322 | 0 |
| 2018 | 7,666 | 91,992 | 398 | 0 |
| 2019 | 7,656 | 91,872 | 341 | 0 |
| 2020 | 7,531 | 90,372 | 328 | 0 |
| 2021 | 7,448 | 89,376 | 378 | 0 |
| 2022 | 7,502 | 90,024 | 324 | 0 |
| 2023 | 7,391 | 88,692 | 321 | 1 |
| 2024 | 7,229 | 86,748 | 298 | 0 |
| 2025 | 7,086 | 85,032 | 307 | 0 |
Total: 15 samples, 1,356,192 uint32 values, 5,424,768 bytes. Every year has
max well above 65,535 (about 25% of values exceed it), 27-34% zeros, and
roughly 37-42k distinct values.

## Caveats

- Tot_MMBtu is EIA-compiled (reported quantity x reported heat content), not
  a meter reading.
- In 2011-2024 the published Page 1 sheet does not mark annual respondents
  (a `Respondent Frequency` column exists only from 2025). Their monthly
  values are EIA allocations of annual totals. A uniform value-independent
  filter is impossible, so they are kept.
- MSB/MSN are the biogenic and non-biogenic split of the same municipal solid
  waste burn. They are separate published rows, and a probe found them
  identical in 1 of 56 pairs in 2025.

## Verification

`verify.sh` re-derives every sample with an independent regex SpreadsheetML
scanner (no ElementTree, no code shared with the builder) and compares the
samples byte for byte. It also checks the source SHA-256 values, every index
field, uniqueness, and the manifest totals. It rejects samples with fewer
than 1,000 distinct values, ≥ 80% zeros, or max ≤ 65,535.
