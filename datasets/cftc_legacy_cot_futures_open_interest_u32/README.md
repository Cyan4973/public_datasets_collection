# CFTC Legacy Commitments of Traders (Futures Only): Open Interest and Position Columns, UInt32

Source: U.S. Commodity Futures Trading Commission (CFTC), Historical Compressed
legacy reports (futures only),
<https://www.cftc.gov/MarketReports/CommitmentsofTraders/HistoricalCompressed/index.htm>.

## License

US Government work, public domain. CFTC Web Policy
(<https://www.cftc.gov/WebPolicy/index.htm>, "Copyright" section, checked
2026-12-20): "Government information at the CFTC website is in the public
domain. Public domain information may be freely distributed and copied, but it
is requested that in any subsequent use the CFTC be given appropriate
acknowledgement." The COT history files are CFTC-produced statistics, not
third-party content.

## Material

Each week the CFTC publishes, for every reportable
futures contract market, the total open interest and the open positions held by
reportable noncommercial traders (long / short / spreading), reportable
commercial traders (long / short) and nonreportable traders. The units are
futures contracts. The annual history file `deacotYYYY.zip` holds one member.
It is a 129-column CSV with
one row per (contract market, report date) for that calendar year. Rows come in
contract-market blocks, with report dates descending inside each block.
The member is named `Annual.TXT` for 1998-2002, `annual_2007.txt` for 2007 and
`annual.txt` for every other year. The parser accepts exactly one member
matching `annual(_YYYY)?.txt`, case-insensitively.

Resources: the 28 complete annual files 1998-2025, 36,399,593 bytes zipped,
each pinned in `sources.tsv` (URL, byte size, Last-Modified, SHA-256, all
observed on 2026-12-20).
These files are excluded:
- `deacot1986.zip` to `deacot1997.zip`: the position unit changes in 1998.
  The CFTC HistoricalCompressed page says: "Beginning in 1998, Commitments of
  Traders grain data has been reported in contracts rather than bushels". In
  1986-1997, 3,257 rows of 5,000-bushel grain markets (CBT/KCBT/MGE corn,
  wheat, soybeans, oats, etc.) are in thousand bushels, 5x the contract count.
  For example, CBT wheat open interest is 468,710 on 1997-12-30 (thousand
  bushels) and 115,311 on 1998-12-29 (contracts). Data before September 1992
  are also semi-monthly, and CFTC flags errors in their mid-month data.
- `deacot2026.zip`: the current year, still republished weekly.
- `deacot1986_2016.zip`: a bundle that duplicates the annual files.

## Series (all primary, uint32 little-endian, one sample per annual file)

| series | CFTC column |
|---|---|
| `cot_open_interest_all_u32` | Open Interest (All) |
| `cot_noncommercial_long_all_u32` | Noncommercial Positions-Long (All) |
| `cot_noncommercial_spreading_all_u32` | Noncommercial Positions-Spreading (All) |

Sample path: `samples/<id>/<series>/deacotYYYY.bin`. The value count equals the
data-row count of that year: from 2,782 rows (2001) to 17,316 rows (2025, 413
markets). The median is 7,601.5 rows. Realized output: 3 series x 28 samples =
84 samples. Each series has 248,420 values and 993,680 bytes, so the total is
2,981,040 bytes.

All three are published counts of futures contracts. A few 1,000-bushel
contracts are labelled "(THOUSAND BUSHELS)" by CFTC, which equals their
contract count: MidAmerica corn, MidAmerica soybeans and CBOT mini soybeans,
322 rows in 1998-2010. The build and verify both fail on any other row
labelled in thousand bushels. Per-year counts of the allowlisted rows are in
`filtered/<id>/build_stats.json`. Values reach the upper bytes of u32: the
largest open interest is 17,721,954 (3-month Eurodollars, 2018). Share of
values above 65,535: open interest 45.8 %, noncommercial long 14.8 %,
noncommercial spreading 7.0 %.

From 2010, CFTC also publishes "Consolidated" rows (S&P 500, NASDAQ-100 and
DJIA Consolidated), which give combined-equivalent positions across the
contract sizes of one index. These are native published rows and are kept.
In them the long/short identity can be off by ±1 because of CFTC rounding.

Deliberately not emitted:
- Change-in columns: derivable from consecutive rows.
- `Noncommercial Positions-Short (All)` and `Commercial Positions-Short (All)`.
  The build rehearsal emitted them, and the Strict v2 intra-recipe check flagged
  each one as a sibling clone of the matching long column
  (commercial: fdist 0.030, d_bf 0.005, c_top3 0.011; noncommercial: fdist 0.099,
  d_bf 0.013, c_top3 0.018).
- `Commercial Positions-Long (All)`. It was emitted until the 1998-2025 scope
  cut. On the 28-file scope, Strict v2 flagged it as a sibling clone of open
  interest (fdist 0.094, d_bf 0.033, c_top3 0.033): commercial longs are the
  largest component of OI in most markets, so the two columns have the same
  statistical shape. Open interest is kept as the headline column.
- `Nonreportable Positions-*` and `Total Reportable Positions-*`. Each is a
  residual of OI and the other position columns (OI = NC long + NC spreading +
  Comm long + NonRep long) and is not emitted.
- `(Old)`/`(Other)` crop-year splits: these are sub-partitions of `(All)`.
- `% of OI`: percentages, a different unit.
- `Traders-*`: trader counts, a different quantity.
- Concentration ratios: percentages.
- Market names and codes, dates, contract units: metadata.

## Conversion and missing values

Columns are located by stripped, case-insensitive header name. Each cell is
whitespace-stripped and must be a non-negative ASCII decimal integer ≤ 2^32−1.
It is packed `<I` in native file row order. The following are all fatal: blank
or non-integer cells, rows without exactly 129 fields, report dates outside the
file's year, fewer than 1,000 rows, a missing or duplicated header column, more
than one zip member, a zip CRC error, or a row whose `Contract Units` contain
"THOUSAND BUSHELS" when its `Market and Exchange Names` is not one of the three
allowlisted 1,000-bushel contracts. Nothing is dropped or imputed.

## Scripts

- `download.sh` fetches the 28 zips with resumable curl. Every file must match
  its pinned size and SHA-256, and a missing pin is an error. It then runs
  `scripts/cftc_cot.py check-zip`, which applies the full semantic validation,
  on every file, and writes `downloads/<id>/observed_sha256.tsv`. It then
  deletes any undeclared `deacot*.zip` left in the download directory by
  earlier revisions (1986-1997).
- `build.sh` writes the samples, `index/<id>/samples.jsonl` (with `source_year`,
  `min`, `max`, `sha256`) and `filtered/<id>/build_stats.json`.
- `verify.sh` independently re-parses every zip, re-applies the unit guard,
  and compares every value. It
  checks the index fields, the per-sample hashes, min/max, and the manifest
  `sample_count`/`total_size_bytes`. It rejects constant samples, samples with
  fewer than 50 distinct values, and duplicate samples, and requires a median of
  at least 1,000 values per series.

## Caveats

- One sample is one column of one annual history file. That file is the
  distribution unit CFTC publishes for history. Single-market blocks (about 20
  to 50 rows) and single report dates (60 to 400 rows) are far below the
  sample floor.
- HTTP Last-Modified was touched on 2026-01-15 for 2022-2024 and on 2026-12-18
  for 2025. The content is byte-identical to Wayback captures (2023 since
  2024-12, 2024 since 2025-01, 2025 since 2026-04). If CFTC ever changes a past
  file, the size or SHA-256 check fails the download and the pins must be
  refreshed.
- The short columns and commercial long were dropped as sibling clones (see
  above). Strict v2 re-run on the final 3-series, 28-file output does not flag
  the three kept series against each other or against the reference corpus.
  The nearest external family is at least 0.35 away in fdist, against a clone
  threshold of 0.15.
- The three series come from one table, so they are correlated row by row,
  and values drift slowly from week to week within each market block.
