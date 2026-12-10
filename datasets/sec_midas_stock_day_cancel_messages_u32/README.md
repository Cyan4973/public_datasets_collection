# SEC MIDAS per-security-day order-cancel message counts (uint32)

The `Cancels` column of every quarterly SEC MIDAS **Metrics by Individual
Security** release, from 2012 Q1 to 2026 Q3. Each value is the number of full or
partial order-cancel messages that the SEC's Market Information Data Analytics
System (MIDAS) saw on the exchange direct feeds for one US-listed security
(stock or ETF) on one trading day.

- Source page: <https://www.sec.gov/data-research/sec-markets-data/marketstructuredata-security>
- Files: 59 zips, 1,030,703,522 bytes in total. `resources.tsv` pins each
  quarter's URL, Content-Length, Last-Modified and CSV member.
- Output: series `sec_midas_cancels_u32`, one raw little-endian `uint32` sample
  per quarterly CSV, in native file row order (Date, then security/ticker).
  Realized: 59 samples, 22,791,880 values, 91,167,520 bytes. A quarter has
  290k (2013 Q1) to 586k (2026 Q3) rows, so 1.16 to 2.35 MB per sample.

## License

SEC staff produce this as a US federal government work. The sec.gov policy page
(<https://www.sec.gov/privacy>, "Website Dissemination") says: "Information
presented on sec.gov is considered public information and may be copied or
further distributed by users of the web site without the SEC's permission.
Please consider appropriate citation to the SEC as the source."
`download.sh` saves that page and fails if the statement is missing.

## Source quirks handled

- The 2012 Q1 file is named `individual_security_2012_q10.zip`. The listing page
  labels it "2012 Q1", and it contains `q1_2012_all.csv` with dates starting
  20120103. `resources.tsv` maps it to (2012, 1). The scripts require the pinned
  quarters to be exactly 2012Q1..2026Q3 with no duplicates, and every row's Date
  to fall inside its file's quarter. So the file cannot be counted twice or
  under the wrong quarter.
- 2019 Q4 is hosted under `/files/node/add/data_distribution/`, not under the
  `metrics-individual-security/` path.
- `individual_security_2014_q2.zip` holds a single stored inner zip
  (`Market Activity by Individual Security 2014 Q2/individual_security_2014_q2.zip`),
  and the inner zip holds `q2_2014_all.csv`. The parser opens the inner zip only
  for this pinned member path.
- Most zips also contain a `README.txt`, `README_q.txt` or `README2_q.txt`.
  These are excluded. Any member other than the expected CSV and a README is
  fatal. 2018 Q2, 2022 Q3 and 2022 Q4 have no README.
- The server sends no ETags, so the size is pinned and the zip CRC is checked.
  The SHA-256 of every zip from the 2026-12-10 download is pinned in the
  `sha256` column of `resources.tsv`, and `download.sh` enforces it.
- Cancels is `-1` in two cells (2012 Q3 TRIO 20120906 and 2012 Q4 EAGL
  20121129). A count cannot be negative, so these are treated as an
  invalid-value sentinel under the missing-value policy (see below).
- 2016 Q1 has 142 rows whose metric cells are all empty (for example ASBI on
  20160104). These are missing values.
- SEC asks automated clients to declare a User-Agent. The scripts send one by
  default, and `SEC_USER_AGENT` overrides it.

## Feed-coverage changes (part of the real series)

These come from the README files inside the zips. They change the level of the
counts over time and are kept as-is.

- 2012 to April 2017: Cancels come from the order-based exchanges' direct feeds
  (Arca, Bats-Y/BYX, Bats-Z/BZX, Boston, CHX, EDGA, EDGX, Nasdaq, NSX, PHLX).
  NYSE and Amex were read from level-book feeds.
- 1 May 2017: MIDAS switched from the NYSE Ultra level-book feed to the NYSE
  Integrated Feed (NIF), and NYSE order events are counted from then on.
- 9 April 2018: NYSE reports all events for all symbols.
- 21 May 2018 and 4 November 2019: NSX and CHX start reporting trades against
  hidden orders. This affects the other columns more than Cancels.
- The later READMEs add MEMX and MIAX (Pearl Equities) to the direct-feed list.
- The set of securities changes every quarter (listings, delistings, and ETFs
  alongside stocks). The page describes more than 4,800 securities.

## Conversion

`scripts/midas_cancels.py build` does the following for each pinned quarter:

1. Opens the zip (or the nested zip for 2014 Q2) and checks the member layout.
2. Streams the CSV with `csv.reader` and finds `Cancels` and `Date` by header
   name. A missing header is fatal.
3. For each row, checks the field count and that Date lies within the quarter.
   Date must match `^[0-9]{8}(\.0*)?$`. The 2016 Q1–Q4 files write it as a
   float (`20160104.0`); other years write a plain `YYYYMMDD`.
4. Parses Cancels as `^[0-9]+(\.0*)?$`, so `151289.0` is accepted and any
   fractional part other than zeros is fatal. The value must be in 0..2^32-1.
5. Packs the values into a little-endian `uint32` sample.

**Missing values:** a cell that is empty or `NA`/`NaN`/`N/A`/`NULL`/`None`
counts as missing. The row is dropped and counted (`missing_cancels_rows` in the
index). The exact token `-1` is dropped and counted separately as
`invalid_sentinel_rows`. Any other negative value is fatal. More than 1% dropped
cells in any quarter is fatal. No value is ever zero-filled. Realized: 142
missing cells (all in 2016 Q1) and 2 `-1` cells out of 22,792,024 source rows.

`verify` re-derives every sample with a second parser (whole-member decode,
line split, `Decimal` integrality) and compares bytes, row counts, missing
counts, index statistics and SHA-256. It also checks the manifest totals and
rejects constant, low-diversity or all-16-bit samples.

## Why only Cancels

LitTrades, Hidden and OddLots are mostly below 65,535, so storing them as
uint32 would leave the upper bytes empty. Ranks and volumes are other
quantities (deciles, or thousands of shares as decimals). None of them is
emitted. In the realized Cancels output, per-quarter medians run from 13.8k
to 40.1k and maxima from 7.0M to 105.0M (global maximum 104,961,634). 30.3% of
all values are above 65,535.

## Run

```bash
bash staging/sec_midas_stock_day_cancel_messages_u32/download.sh   # ~1.03 GB
bash staging/sec_midas_stock_day_cancel_messages_u32/build.sh
bash staging/sec_midas_stock_day_cancel_messages_u32/verify.sh
```

All three scripts honour `DATA_DIR` (default `.data`) and write logs under
`$DATA_DIR/logs/sec_midas_stock_day_cancel_messages_u32/`.
