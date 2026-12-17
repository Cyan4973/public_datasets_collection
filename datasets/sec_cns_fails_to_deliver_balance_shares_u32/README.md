# SEC fails-to-deliver share balances (NSCC CNS), uint32

This recipe takes the `QUANTITY (FAILS)` column of every SEC **Fails-to-Deliver
Data** half-month file, from `cnsfails200907a` (first half of July 2009) to
`cnsfails202611b` (second half of November 2026). Each value is the aggregate
net balance of shares that failed to be delivered for one US equity security
(CUSIP) on one settlement date. NSCC's Continuous Net Settlement (CNS) system
records it, aggregated over all NSCC members. It is a balance outstanding, not
a daily flow.

- Source page: <https://www.sec.gov/data-research/sec-markets-data/fails-deliver-data>
- Files: 418 zips, 550,038,255 bytes. `resources.tsv` pins each file's period
  key, URL, Content-Length, realized member name, Last-Modified (HEAD requests
  on 2026-12-16; the server sends no ETags) and SHA-256 (from the first full
  download on 2026-12-16; `download.sh` and `verify.sh` enforce it).
- Output: series `sec_cns_ftd_quantity_u32`, one raw little-endian `uint32`
  sample per half-month file, in native row order (settlement date, then CUSIP).
  Realized: 418 samples, 23,866,675 values, 95,466,700 bytes; 34,127 to 84,030
  values per sample (median 56,744); every sample has min 1; maximum value
  1,010,000,000; 5.57% of all values above 65535, and at least 3.5% in
  every sample.

## License

The SEC produces this data, so it is a US federal government work. The sec.gov
policy page (<https://www.sec.gov/privacy>, "Website Dissemination") says:
"Information presented on sec.gov is considered public information and may be
copied or further distributed by users of the web site without the SEC's
permission. Please consider appropriate citation to the SEC as the source."
`download.sh` saves that page and fails if the statement is missing. The
accepted `sec_midas_stock_day_cancel_messages_u32` relies on the same basis.

## Scope and homogeneity

- The recipe uses only July 2009 onward. From then on, each month comes as two
  files, `a` (first half) and `b` (second half). Earlier data is packaged as
  monthly files inside quarterly archives. Data before 2008-09-16 also lists
  only balances of at least 10,000 shares, which is a truncated regime.
  Throughout the range used here, the unit is shares, the source system is NSCC
  CNS, and the inclusion rule is the same: every security with a balance.
- `PRICE` (the previous close, a different quantity) and the identifier and
  text columns are dropped. There is one primary series and no siblings.
- Probe files (200907a, 201910a, 202308b) give: min 1, median 662 / 1,057 /
  782, max 2.0e8 / 1.6e7 / 5.1e7, and 4.5% / 5.7% / 4.0% of values above 65535.
  The values are heavy-tailed share counts that use the upper bytes of `uint32`.

## Source quirks handled

- The page links files under four path prefixes:
  `/files/data/fails-deliver-data/`,
  `/files/data/frequently-requested-foia-document-fails-deliver-data/`
  (mostly 2009-2017), `/files/node/add/data_distribution/` (2020-02a to
  2020-04b) and `/files/data/other/fails-deliver-data/` (202308b, 202605a/b).
  Guessed paths return 404s, so every URL is pinned from the page.
- `cnsfails201910a_0.zip` and `cnsfails202308b_0.zip` carry a `_0` suffix.
  Each is the only copy the page lists for its period. The period key comes from
  the name (`YYYYMM` + `a`/`b`). The scripts require exactly one file per key
  for the contiguous range 200907a..202611b, which is 418 keys.
- Each zip holds one latin-1 text member, with CRLF line ends in early files
  and LF in later ones. Upstream naming is not uniform: 201305a, 201305b and
  201306b hold `cnsfail...txt` (no `s`), 202204b holds
  `SEC Failed To Deliver April 2022 second half.txt`, and 89 members from
  202205b onward are named `cnsfailsYYYYMMx` with no extension (93
  non-canonical names in total, all recorded in `resources.tsv`). The scripts
  therefore require exactly one member (ignoring any `__MACOSX/` debris; none
  was found), treat its name as informational, and log a warning for
  non-canonical names. Identity is checked from the content instead: the exact
  header line, settlement dates inside the file's month (0 out-of-month rows
  realized), and the trailer record count.
- `download.sh` treats transport and structure failures as fatal (size, zip
  CRC, a single member, the table header prefix). Content-policy
  deviations are written to `downloads/<id>/content_warnings.tsv` and do not
  abort the run. `build.sh` and `verify.sh` enforce the full policy strictly.
- Each member ends with `Trailer record count N` and
  `Trailer total quantity of shares S`. The parsers require N to equal the
  number of data lines. When no line was skipped, they also require S to equal
  the sum of the quantities. This catches truncated or altered members.
- The SEC requires a declared User-Agent. The scripts send one, and
  `SEC_USER_AGENT` overrides it. Downloads pause 0.3 s between requests, well
  below the SEC's 10 requests/s limit. Large transfers resume with `curl -C -`
  and are bounded by stall time (`--speed-limit/--speed-time`), not by
  `--max-time`.

## Missing-value policy

- The header, the two trailer lines and empty lines are not data.
- A data line is kept only when it has exactly 6 fields and field 3 is all
  ASCII digits. Any other line is skipped and counted per file
  (`skipped_bad_fieldcount`, `skipped_bad_quantity`).
- A quantity of 0 is dropped and counted (`zero_quantity_dropped`). None
  occurs in the realized range.
- Realized skips: 2 of 23,866,677 data lines, both in 202104b, where the
  description `DMY TECHNOLOGY GROUP INC IV | ` carries an embedded pipe
  (7 fields). They are skipped per the 6-field rule, not repaired; the trailer
  record count still matches (it counts them as data lines) and the trailer
  total check is waived for that file only because a line was skipped (a
  manual check confirms the trailer total equals the sum including those two
  rows, 351 and 2,306 shares).
- More than 0.1% skipped or dropped lines in a file is fatal.
- A quantity at or above 2^32, or a malformed settlement date, is fatal.
- More than 1% of rows whose settlement date falls outside the file's month is
  fatal, because it means the file is mislabelled.

## Conversion and verification

`scripts/ftd.py build` decodes the member, walks the lines, splits each on `|`,
and packs field 3 as `array('I')` in little-endian order. It writes
`samples/<id>/sec_cns_ftd_quantity_u32/cnsfailsYYYYMMx.bin` and
`index/<id>/samples.jsonl`. Each index row also records the period, the source
URL, the first and last settlement date, the skip and drop counts, min, max,
median, the distinct count, the fraction of values above 65535, and the sha256.

`scripts/ftd.py verify` re-derives every sample with a second parser. That
parser classifies lines with anchored regular expressions over the whole member
text. The script checks byte equality, the counts, the statistics and the
manifest totals. It rejects samples that are constant, have fewer than 1,000
values or fewer than 100 distinct values, or have no value above 65535. Both
parsers also run a synthetic self-test that covers CRLF/LF, embedded pipes, a
non-digit quantity, zero, overflow, trailer mismatch and the skip threshold.
