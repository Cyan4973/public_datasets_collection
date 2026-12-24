# FEC Operating Expenditures: committee disbursement amounts, exact cents (int64)

The US Federal Election Commission publishes an Operating Expenditures bulk
file (`oppexp<YY>.zip`) for each two-year election cycle. It holds every
itemized operating-expenditure disbursement (Schedule B) reported by federal
candidate committees, PACs and party committees. This recipe emits the
`TRANSACTION_AMT` column (`NUMBER(14,2)` US dollars) of every row as **exact
signed int64 cents**, one sample per cycle file, rows in published order, for
all 11 cycles 2004..2024.

This is the int64 retry of the rejected `fec_oppexp_committee_disbursement_amount_cents_i32`
attempt (see `attempts/20261221_rejected_fec_oppexp_committee_disbursement_amount_cents_i32.md`):
real disbursements exceed 2^31 cents ($21.47M) in 7 of 11 cycles, so int64 is
the narrowest honest width.

## Source and license

- File description / schema: https://www.fec.gov/campaign-finance-data/operating-expenditures-file-description/
- Header file: https://www.fec.gov/files/bulk-downloads/data_dictionaries/oppexp_header_file.csv
- Zips: `https://www.fec.gov/files/bulk-downloads/<YYYY>/oppexp<YY>.zip` (302 to the FEC's public S3 bucket)
- License: US Government work, not subject to copyright (17 U.S.C. 105). The
  description page states "This information is produced and disseminated at
  U.S. taxpayer expense" (`download.sh` checks this sentence). The sale-or-use
  restriction of 52 U.S.C. 30111(a)(4) is about individual contributors'
  names and addresses. The recipe writes no text, only amounts.

## Resources (`resources.tsv`)

| cycle | bytes | pin |
|---|---|---|
| 2004..2014 | 25.7-45.4 MB each | Content-Length, multipart ETag (15 MiB parts), s3cmd md5, member CRC-32/size |
| 2016..2020 | 51.9-64.6 MB each | Content-Length, multipart ETag (8 MiB parts), member CRC-32/size |
| 2022, 2024 | 61.9 / 67.9 MB | **live**: regenerated weekly by the FEC; size/ETag/Last-Modified captured at download time |

The total download is about 520.5 MB. Each zip holds one `oppexp.txt`. The 11
members add up to about 3.36 GB uncompressed. They are streamed and never
extracted.

## Pipeline

- `download.sh` first fetches the description page and header file and checks
  them: the taxpayer-expense sentence, `TRANSACTION_AMT NUMBER (14,2)`, and
  exactly the 25 pinned columns. It then fetches each cycle:
  - A HEAD request gets the served size and ETag. For 2004..2020 these must
    equal the pins.
  - curl downloads with resume and stall detection (`-C -`, `--speed-limit
    1024 --speed-time 120`, no `--max-time`).
  - `scripts/oppexp.py validate-zip` recomputes the S3 multipart ETag from
    the bytes, checks the s3cmd md5 where pinned, and checks the member
    name, deflate method, CRC-32 and size. It re-inflates the whole member,
    applies the line-shape policy, and writes
    `downloads/<id>/provenance/<cycle>.json`.
  - For the live cycles, a `.part` file is resumed only if its recorded ETag
    is unchanged. If the object changes during the download, the cycle is
    retried once from scratch.
- `build.sh` (`scripts/oppexp.py build`) works only from local files. It
  checks each zip's sha256 against its provenance record (and the pins for
  2004..2020). It then streams the member, splits each line on `b'|'`,
  computes `Decimal(field[13]) * 100` with an integrality assert, and writes
  `samples/<id>/oppexp_transaction_amount_cents_i64/oppexp_<cycle>.bin` as
  little-endian int64. It also writes `index/<id>/samples.jsonl` (cycle,
  source ETag/sha256, counts, min/max from the stored int64) and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh` (`scripts/oppexp_verify.py`) does not import the build module.
  It re-derives every sample with its own code: a ZIP central-directory
  parse, raw-deflate inflation with CRC-32 and length checks, a pipe-counting
  field locator, and integer cents arithmetic without Decimal. It then
  compares bytes, sha256, index fields and counts, and checks for
  degeneracy (≥ 1000 values, ≥ 500 distinct, no value > 50%, negatives
  present), for at least one |value| ≥ 2^31, and that the manifest totals
  match.

## Policies

- **Rows kept**: every published row. Memo rows (`MEMO_CD = 'X'`, 10-30% of
  rows) are kept as published. These are memo entries and itemization
  subtotals that the FEC leaves out of totals. Amended and termination report
  rows are kept too. Nothing is deduplicated or filtered by amount. Every
  cycle gets the same policy.
- **Missing values**: blank lines are skipped. A malformed line (field count
  ≠ 26, or a non-empty trailing field) is dropped and counted, and the build
  fails if they exceed 0.01% of a cycle. An empty `TRANSACTION_AMT` is
  dropped and counted, with a failure above 1%. Any other non-decimal token,
  or a sub-cent digit, is fatal. Zeros and negatives (refunds, voids) are
  kept.
- **Sample boundary**: one sample per two-year cycle file, which is the
  source's natural record. That gives 11 samples, the full closed-cycle
  population. Cycles are not split to raise the count.

## Drift caveat

The FEC rewrites the 2022 and 2024 zips every week, as amendments arrive. The
ETags used for the accepted build are recorded in the index
(`source_etag`, `source_last_modified`). A later re-download changes those two
samples slightly. `verify.sh` then reports a mismatch with the manifest
`total_size_bytes` until the manifest is refreshed. The 2004..2020 files are
fixed by their pins, and a re-publication of one of them fails loudly.

## Probe facts (2026-12-23)

- Every probed line had 26 fields (25 columns plus a trailing `|`). There is
  no header line and no CR.
- In a 3 MiB prefix of 2010 (109,787 rows): 6 empty amounts, 1.6% negatives,
  42% whole-dollar amounts, max 1.96e8 cents.
- In a 3 MiB prefix of 2020 (105,998 rows): 0 empty amounts, 0.8% negatives.
- A Strict v2 pre-check on those two prefixes gave **STRONG**. The nearest
  family was `irs_soi_eo_extract990_total_revenue_assets_usd_i64`
  (total assets) at fdist 0.447, with no clone among the int64 money
  families: IRS 990, SEC FSD/13F/Form D, QCEW wages, USDC.
- Expected output: about 18 M values, about 145 MB.

## Realized build (download 2026-12-23)

- 11 samples, 18,112,563 values, 144,900,504 bytes (per cycle 954,704 ..
  2,310,524 values; median 1,655,964).
- 267 empty amounts dropped (2004..2012 only, at most 125 per cycle);
  0 malformed lines; 0 blank lines.
- Memo rows kept: 155,322 (2004) .. 786,083 (2020) per cycle.
- Negatives 6,750 .. 25,530 per cycle; 74 values with |v| >= 2^31 across
  7 cycles; overall range -1,602,452,612 .. 11,998,001,000 cents.
- Distinct values per cycle 191,370 .. 368,244; the most common value
  fills at most 1.53% of a cycle.
- 2022 / 2024 as served at download: ETags `bb2500c1...-8` and
  `21018b93...-9` (full values in the index and provenance records).
