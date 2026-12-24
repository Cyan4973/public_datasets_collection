# SEC Form 13F information-table position share counts (SH rows), 2014q1–2022q4, uint32

Number of shares held in every equity position (`SSHPRNAMTTYPE = SH`) reported in Form 13F-HR
information tables. The source is the 36 **thousands-era** SEC DERA Form 13F quarterly data sets
from `2014q1` through `2022q4`. The output is one little-endian `uint32` sample per data set: the
`INFOTABLE.tsv` `SSHPRNAMT` column of the SH rows, in published file order.

- Source page: <https://www.sec.gov/data-research/sec-markets-data/form-13f-data-sets>
- Resources: 36 zips pinned in `resources.tsv`, 1,738,805,156 bytes in total, 38.1 to 64.1 MB each.
  All 36 carry Last-Modified 2024-03-12 (an SEC regeneration). Each row pins the URL, Content-Length,
  Last-Modified, INFOTABLE member path, member CRC-32 and uncompressed size (151–265 MB; 7.18 GB in
  total, streamed rather than extracted). The `sha256` column is filled from the first driver download,
  and `download.sh` enforces it once present.
- License: US federal government work. sec.gov "Website Dissemination": *"Information presented on sec.gov
  is considered public information and may be copied or further distributed by users of the web site
  without the SEC's permission. Please consider appropriate citation to the SEC as the source."*
  (<https://www.sec.gov/privacy>; `download.sh` re-checks this text.) This is the same basis as the
  accepted SEC recipes (13F VALUE, FTD, MIDAS, Form D, N-PORT).

## Relation to `sec_form13f_infotable_holding_value_usd_i64` (same product, different file set and quantity)

- **Disjoint files.** The accepted i64 recipe pins only the 16 dollar-era zips (`2023q1` onward).
  This recipe pins only `2014q1`..`2022q4`. No zip is shared. The parser refuses any label or window
  after 2022-12-31, and `download.sh` refuses any pinned URL outside 2014q1..2022q4, so a 2023+ zip
  is never pulled. Every SUBMISSION.tsv filing date must also be on or before 2022-12-31.
- **Different quantity.** The i64 recipe emits `VALUE`, the market value in whole USD. This recipe
  emits `SSHPRNAMT` on SH rows, a **share count**. That is a different column, a different unit and
  a different distribution (no price factor; heavy round-lot structure). `VALUE` is not read here.
- Shared: the publisher, the filing population (13F institutional managers) and the zip layout. A judge
  may still see this as the same product family. That is the main novelty risk, and it is stated
  here plainly. The scout's pre-screen found the nearest family to be `sec_cns_ftd_quantity_u32`, at
  fdist 0.283 on a partial 2018q1 decode. The gate's full Strict v2 result decides.

## Quantity

SEC readme (identical in every zip, since all were regenerated in 2024):
*"SSHPRNAMT — Number of shares or principal amount. NUMBER(16)"* and *"SSHPRNAMTTYPE — Shares (SH) or
principal amount (PRN) type. VARCHAR2(10)"*. `download.sh` and the build check these phrases in each
zip's `FORM13F_metadata.json` and readme.

- Only rows whose `SSHPRNAMTTYPE` is exactly `SH` are kept. PRN rows (bond principal in currency
  units, a different unit) are excluded and counted, and so is any other type token.
- The value is a non-negative share count, so it is stored as `uint32`. The 2018q1 probe gave a median
  of about 10,900 shares, 21.5% of values above 65,535, and a maximum of 327,053,880. A 32-bit
  container is therefore justified and the upper bytes are used.

## Header

All probed zips (2013q3, 2017q1, 2022q4 by range read) carry the same 15-column header:
`ACCESSION_NUMBER, INFOTABLE_SK, NAMEOFISSUER, TITLEOFCLASS, CUSIP, FIGI, VALUE, SSHPRNAMT,
SSHPRNAMTTYPE, PUTCALL, INVESTMENTDISCRETION, OTHERMANAGER, VOTING_AUTH_SOLE, VOTING_AUTH_SHARED,
VOTING_AUTH_NONE`. The header did not change over 2013–2022, because SEC regenerated every zip with one
schema. The parser requires this exact header and still looks the columns up by name.

## Sample boundary

One sample is one published quarterly data set `INFOTABLE.tsv`, which is SEC's versioned release unit.
Each data set holds the filings dated in one calendar quarter. Rows stay in file order, grouped by
accession, with each filing's positions in filing order.

- Scope: all 36 quarters 2014q1–2022q4, i.e. the full population matching the dataset id. 2013q2 (a
  1.9 MB start-up file), 2013q3 and 2013q4 are left out to keep the claimed 2014–2022 scope exact.
- Amendments (`13F-HR/A`) are kept as published, as in the i64 recipe, so some positions repeat. The
  index records kept rows per submission type for each data set. The README table below is filled in
  after the build.
- Alternative boundary, not used: one sample per filing. That would give hundreds of thousands of
  mostly sub-1,000-row tables (the same reasoning as the i64 recipe).

## Parsing and missing values

- The table is UTF-8 TSV with unquoted fields. The parser splits on `\n` (stripping a trailing `\r`)
  and on tab only. A row whose field count differs from the header is rejected and counted. More than
  0.05% rejects in a data set is fatal.
- `SSHPRNAMT` on SH rows is parsed **strictly**: only `^[0-9]+$` is accepted, and leading zeros are
  counted. Every other token is dropped and counted by class:
  `missing` (blank), `negative`, `decimal`, `scientific`, `other_malformed`, `overflow_ge_2p32`.
  Up to 200 examples per data set, with accession, INFOTABLE_SK and the raw token, go to
  `filtered/<id>/ingest_stats.json`. Nothing is rounded or clamped.
- If more than 0.01% of a data set's SH rows are rejected, the build fails. The remedy is to swap that
  quarter out of `resources.tsv` and document it.
- Zero share counts are kept as published and counted.
- `verify.sh` re-derives every sample independently. It uses a text-mode reader, `str.split`, and
  str-method token classification, then packs each value with `int.to_bytes`. It compares the bytes and
  every count. It then recomputes the min, max, median, distinct values, zeros and >65535 count from
  the **stored** uint32 bytes. It rejects constant, low-diversity (<1000 distinct), >50%-single-value
  or hollow (<1% above 65535) samples.

## Realized output

First build, 2026-12-24 (the per-data-set figures are in `index/<id>/samples.jsonl` and the build log):

- 36 samples (2014q1..2022q4). 72,284,194 uint32 values, 289,136,776 bytes. Sample sizes run from
  1,567,719 values (6.27 MB, 2014q1) to 2,664,180 values (10.66 MB, 2022q1); the median is 1.92M.
- SH rows: 72,284,222. Rows dropped: 28, all `overflow_ge_2p32` (filer errors such as `144812696492`,
  `981939705999999`, or repeated `4500000000`). At most 5 in any data set, about 0.0002% of its SH rows,
  far below the 0.01% threshold. No blank, negative, decimal, scientific-notation or other malformed
  token appears in any data set. Field-count rejects: 0.
- PRN rows excluded: 606,860. Other type tokens: 0.
- Zeros kept as published: 600,228 (0.83%; per data set 0.3%–1.3%, higher from 2018q4 on).
- Share above 65,535: 26.9% overall (23.8%–31.5% per data set); 146,887 values >= 2^24.
  36 values >= 2^31 are kept; they include likely filer errors that fit in uint32, e.g. 3,950,213,500
  in 2019q1. Medians run from 10,000 to 19,652 shares, and 361k–451k distinct values per data set.
- Amendment (`13F-HR/A`) rows kept as published: 5,193,099 (7.2%; 2.9%–14.9% per data set, highest in
  2019q2). 198 rows whose SUBMISSION.tsv type is `13F-NT` (11) or `13F-NT/A` (187) are kept as published.
  The per-type counts are in `rows_by_submission_type`.
- The SHA-256 of every zip is pinned in `resources.tsv`, from the first driver download.

## Files

- `resources.tsv`: the 36 pinned data sets.
- `scripts/form13f_shares.py`: `validate-zip`, `build`, `verify` and `selftest`. The selftest runs a
  synthetic zip through both parsers. It covers BOM, CRLF/LF line endings, a short row, PRN rows, a
  lowercase `sh` type, every reject class, the 2^32-1/2^32 boundary, leading zeros and chunk
  boundaries, and it checks that the reject threshold is enforced.
- `download.sh`, `build.sh`, `verify.sh`. They follow the standard `DATA_DIR` contract, and logs go to
  `.data/logs/sec_form13f_2014_2022_infotable_position_shares_u32/`.
