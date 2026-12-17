# SEC Form 13F information-table position market value (whole USD), int64

Market value, in whole US dollars, of every position reported in Form 13F-HR
information tables. Source is every **dollar-era** SEC DERA Form 13F data set:
the 16 published data sets from `2023q1` through `01sep2026-30nov2026`. The
output is one little-endian `int64` sample per data set, holding the
`INFOTABLE.tsv` `VALUE` column in published file order.

- Source page: <https://www.sec.gov/data-research/sec-markets-data/form-13f-data-sets>
- Resources: 16 zips pinned in `resources.tsv`, 1,346,933,898 bytes in total, 68.9 to 109.1 MB each.
  Each row pins the URL, Content-Length, Last-Modified, INFOTABLE member path, member CRC-32 and uncompressed size.
- License: US federal government work. sec.gov "Website Dissemination": *"Information presented on sec.gov
  is considered public information and may be copied or further distributed by users of the web site
  without the SEC's permission. Please consider appropriate citation to the SEC as the source."*
  (<https://www.sec.gov/privacy>; `download.sh` re-checks this text.)

## Quantity and unit rule

The SEC readme and `FORM13F_metadata.json` (identical in all 16 zips) define `VALUE` as: *"Market
value. Starting on January 3, 2023, market value is reported rounded to the nearest dollar.
Previously, market value was reported in thousands. NUMBER(16)"*.

- Pre-2023 data sets (`2013q2`..`2022q4`) are in thousands and are **excluded** by construction.
- The readme is regenerated and shipped in every zip, so the readme text alone cannot date the unit.
  The recipe therefore enforces two checks per zip, and either failure is fatal:
  1. the zip's own metadata and readme contain "rounded to the nearest dollar";
  2. every `SUBMISSION.tsv` `FILING_DATE` is on or after 2023-01-03, the rule date.
- In the probe, 2023q1 filings ran from 2023-01-03 to 2023-03-31. 2023q1 is transitional: most of its
  filings report period 31-DEC-2022. It is still kept, because its filings fall under the dollar rule by
  filing date. It has the highest share of thousands-style filers (see the table below), but that
  share declines smoothly through all later windows.

### Filers still reporting in thousands (kept as published)

Some managers kept reporting `VALUE` in thousands after the rule change. These rows are **not**
dropped or rescaled, because no published field marks them. The build reports a diagnostic per data
set in `filtered/<id>/ingest_stats.json` under `thousands_diagnostic`. A filing counts as suspect when
the median, over its `SH` rows, of `VALUE / SSHPRNAMT` (the implied price per share) is below $1. The
counts are filled in after the build:

| data set | filings with SH rows | filings with median implied price < $1 | SH rows in those filings |
|---|---|---|---|
| 2023q1 | 7,416 | 1,474 (19.9%) | 564,687 |
| 2023q2 | 7,301 | 992 (13.6%) | 406,256 |
| 2023q3 | 7,305 | 854 (11.7%) | 331,392 |
| 2023q4 | 7,396 | 780 (10.5%) | 282,544 |
| 01jan2024-29feb2024 | 7,668 | 731 (9.5%) | 299,456 |
| 01mar2024-31may2024 | 8,057 | 686 (8.5%) | 272,132 |
| 01jun2024-31aug2024 | 8,032 | 670 (8.3%) | 262,339 |
| 01sep2024-30nov2024 | 8,011 | 629 (7.9%) | 253,331 |
| 01dec2024-28feb2025 | 8,630 | 557 (6.5%) | 214,423 |
| 01mar2025-31may2025 | 8,811 | 528 (6.0%) | 221,868 |
| 01jun2025-31aug2025 | 8,701 | 477 (5.5%) | 230,067 |
| 01sep2025-30nov2025 | 8,463 | 396 (4.7%) | 180,946 |
| 01dec2025-28feb2026 | 9,238 | 420 (4.5%) | 177,271 |
| 01mar2026-31may2026 | 9,622 | 384 (4.0%) | 159,299 |
| 01jun2026-31aug2026 | 9,780 | 403 (4.1%) | 182,792 |
| 01sep2026-30nov2026 | 9,676 | 335 (3.5%) | 160,257 |

The heuristic is coarse. It also flags genuine penny-stock or warrant-heavy portfolios, and it misses
thousands-reporters that hold only a few high-priced shares. Treat the numbers as an order of
magnitude, not a count. The share of suspect filings falls steadily, from about 20% in 2023q1 to
about 3.5% in the newest window. 2023q1 is the worst window but it continues the same trend rather
than forming a separate regime, so the recipe keeps it. Dropping it would not remove the issue,
because thousands-style filings appear in every window.


## Sample boundary

One sample = one published data set `INFOTABLE.tsv`. That file is SEC's versioned release unit: one
table per filing window, compiled from that window's 13F XML submissions. Rows stay in file order,
which is grouped by accession number, so the per-manager magnitude regimes stay contiguous.

- Windows: calendar quarters through 2023q4, then `01jan2024-29feb2024` (2 months), then 3-month
  windows (Mar-May, Jun-Aug, Sep-Nov, Dec-Feb). The recipe checks that the windows are contiguous.
- The windows change length, but the quantity does not change. Each window simply contains the filings
  dated inside it.
- Amendments (`13F-HR/A`) are kept as published, including amendments of pre-2023 periods filed after
  2023-01-03. Some positions therefore appear twice, once in the original and once in the amendment.
  The index records row counts per submission type for each data set.
- Alternative boundary, not used: one sample per filing (accession). That would give hundreds of
  thousands of mostly sub-1,000-row tables, and selecting only the large filings would bias the
  material. The SEC sec_fsd and sec_midas precedents also use the published data set or file as the
  record.

## Parsing and missing values

- The table is UTF-8 TSV with unquoted fields. The parser splits on `\n` (stripping a trailing `\r`)
  and on tab only.
- A row whose field count differs from the header is rejected and counted. More than 0.05% rejects in
  a data set is fatal.
- Empty `VALUE` means missing (row dropped and counted). A non-integer token is malformed (dropped and
  counted). More than 0.05% missing plus malformed in a data set is fatal.
- Zero and negative values are kept and counted. Values outside int64 are fatal.
- Rows whose accession is missing from `SUBMISSION.tsv` are counted. More than 0.1% is fatal.
- `verify.sh` re-derives every sample independently: it uses text mode, `str.split`, and `isdigit`
  plus `int`. It compares the bytes and all counts.

## Width use

`VALUE` is `NUMBER(16)`, a heavy-tailed positive dollar amount. The share of values at or above 2^32
and 2^31 is recorded per sample in the index and in total in `ingest_stats.json`:

- total values >= 2^32: 23,019 of 52,215,190 (0.044%); >= 2^31: 55,130 (0.106%).
- per data set >= 2^32: 675 (2023q1) to 2,797 (01sep2026-30nov2026); every sample has values >= 2^32.
- per-sample maxima: 1.58e11 to 5.53e11 USD.

Most values fit in 32 bits, so the upper bytes are used only by large positions. That is
intrinsic to the quantity: the field is int64-native at the source, and single positions exceed $4.29B.

## Realized output

- 16 samples, 52,215,190 values, 417,721,520 bytes (int64 LE). Per sample: 2,672,308 (2023q2) to
  4,234,472 (01sep2026-30nov2026) values, 21.4 to 33.9 MB.
- 0 field-count rejects, 0 missing and 0 malformed `VALUE` in every data set. 0 negative values.
- Zero values are kept: 7,362 to 55,712 per data set.
- Medians are $235,513 to $459,516. Distinct values are 1.30M to 2.08M per sample.
- 13F-HR/A amendment rows are 3.9% to 11.7% of a data set (counts per sample are in `samples.jsonl`).
- Filing dates span 2023-01-03 to 2026-11-30, and every filing falls inside its data set's window.

## Files

- `resources.tsv`: the 16 pinned data sets.
- `scripts/form13f_value.py`: `validate-zip`, `build`, `verify` and `selftest`. The selftest runs a
  synthetic zip through both parsers, covering BOM, CRLF/LF line endings, a short row, empty and
  malformed `VALUE`, values above 2^32, and chunk boundaries.
- `download.sh`, `build.sh`, `verify.sh`. They follow the standard `DATA_DIR` contract, and logs go to
  `.data/logs/sec_form13f_infotable_holding_value_usd_i64/`.
