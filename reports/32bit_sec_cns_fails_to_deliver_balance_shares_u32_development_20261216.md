# SEC fails-to-deliver (NSCC CNS) share balances, uint32: development report

## Outcome

Accepted `sec_cns_fails_to_deliver_balance_shares_u32`. Its one primary series, `sec_cns_ftd_quantity_u32`, holds the `QUANTITY (FAILS)` column of every SEC Fails-to-Deliver half-month file from `cnsfails200907a` to `cnsfails202611b`.

Each value is the aggregate net balance of shares that failed to be delivered for one US equity security (CUSIP) on one settlement date. NSCC's Continuous Net Settlement system records it, aggregated over all NSCC members. It is a balance level outstanding, not a daily flow.

The quantity is new to the corpus. The SEC families already accepted are MIDAS exchange order-cancel message counts (`sec_midas_stock_day_cancel_messages_u32`), 13F holding values and financial-statement facts. None of them carries post-trade settlement-fail inventories.

## Source and rights

- Source page: https://www.sec.gov/data-research/sec-markets-data/fails-deliver-data
- 418 zips, one per half-month, linked from four sec.gov path prefixes. Each URL is pinned from the listing page.
- Total compressed bytes: 550,038,255.
- Pinned per file in `resources.tsv`: URL, Content-Length, Last-Modified, realized member name and SHA-256. `download.sh` and `verify.sh` both enforce size and SHA-256.
- Rights: a US federal government work published on sec.gov. The sec.gov policy page (https://www.sec.gov/privacy, "Website Dissemination") says: "Information presented on sec.gov is considered public information and may be copied or further distributed by users of the web site without the SEC's permission. Please consider appropriate citation to the SEC as the source." `download.sh` re-fetches that page and fails if the statement is missing. This is the same basis as the accepted `sec_midas_stock_day_cancel_messages_u32`.
- No personal data: the rows are per-security aggregates over all clearing members. No credentials: the User-Agent is a placeholder contact, overridable with `SEC_USER_AGENT`.

## Shape and conversion

- **Sample unit.** Each natural record is one upstream half-month release file. The zip holds a single latin-1, pipe-delimited member with the header `SETTLEMENT DATE|CUSIP|SYMBOL|QUANTITY (FAILS)|DESCRIPTION|PRICE` and two trailer lines (record count, total shares).
- **Conversion.** Field 3 of each 6-field row is parsed as a decimal integer and packed unchanged as little-endian uint32, in native file order (settlement date, then CUSIP). Files are neither re-sorted nor concatenated.
- **Dropped columns.** PRICE (prior close, a different quantity), the identifiers and the description are not emitted. There are no auxiliary series.
- **Scope.** July 2009 onward is one homogeneous regime: two files per month and every security with a non-zero balance. The earlier monthly/quarterly archives are excluded, as is the pre-2008-09-16 regime that only lists balances of at least 10,000 shares.
- **Missing-value policy.** A row with a field count other than 6 or a non-digit quantity is skipped and counted. A quantity of 0 is dropped and counted. More than 0.1% skipped or dropped rows in a file, any value at or above 2^32, a malformed date, more than 1% out-of-month rows, or a trailer mismatch is fatal.
- **Realized policy outcome.** 2 of 23,866,677 data lines were skipped, both in 202104b, where `DMY TECHNOLOGY GROUP INC IV | ` contains a stray pipe. There were 0 zeros and 0 out-of-month rows.
- **Upstream naming quirks.** 93 members have non-canonical names: `cnsfail...` in 201305a/b and 201306b, `SEC Failed To Deliver April 2022 second half.txt` in 202204b, and no extension from 202205b onward. Two zips carry a `_0` suffix: 201910a and 202308b. Identity is enforced from content instead of names.

## Accepted output

- Half-month files: 418 (200907a..202611b, contiguous, one per period key)
- Primary samples: 418
- Primary values: 23,866,675
- Primary bytes: 95,466,700
- Minimum sample: 34,127 values (201910a)
- Median sample: 56,744 values
- Maximum sample: 84,030 values
- Value range: 1 to 1,010,000,000
- Overall quantiles: p10 42, median 992, p90 28,315, p99 452,944, p99.9 3,746,603
- Per-sample medians: 568 to 1,951
- Values above 65535: 5.57% overall, 3.5% to 10.4% per sample
- Values at or above 2^24: 0.021%
- Distinct values: 546,460
- Aggregate decoded SHA-256 (samples concatenated in period order): `fb541eb3a00150a1d459c8c61d757b842a188e6c2241dccddd5813d45a2f85d4`
- Strict v2: STRONG
  - Nearest family: `mast_kepler_ffi_orig_raw_counts_i32` (fdist 0.434, d_bf 0.167, c_top3 0.326)
  - Own best ratio: 2.28 (`zl.tokenize_numeric_sorted`); gap_pct -0.22
  - No redundant series, sibling clones, fill or interleave warnings

## Judge checks

- **Gate.** `gate.py`: PASS, no warnings.
- **Verify.** I reran `verify.sh` myself: OK in 67 s. It includes a byte-identical rebuild by an independent regex parser, the pinned zip hashes, the index statistics and the manifest totals.
- **Offline build.** `build.sh` and `scripts/ftd.py` make no network calls and read only local zips. No credentials appear in any script.
- **Third parser.** My own `csv`-module parse of 200907a, 201305a, 201910a (`_0`), 202104b, 202204b and 202308b (`_0`) matches the emitted uint32 vectors exactly.
- **202104b reconciliation.** The kept sum 2,166,506,939 plus the two skipped quantities (351 + 2,306) equals the trailer total 2,166,509,596.
- **Bytes.** I inspected five samples across 2009 to 2026 with `struct`. The values are heavy-tailed integer share counts. The round lots (100, 200, 500) common in 2009 give way to small odd lots by 2026. The upper bytes are used, no sample is degenerate, near-duplicate or byte-identical to another, and the maxima trace to real rows.
- **Homogeneity over time.** Per-year medians, tail shares and row counts drift smoothly with no regime step. All 418 files carry both trailers. Settlement dates are contiguous and non-overlapping across files, with zero date decreases.
- **Rights.** I read the Website Dissemination statement verbatim in the saved policy page. The listing page confirms the CNS aggregate-balance definition, the 10,000-share regime before 2008-09-16, and the twice-monthly packaging from July 2009.
- **Novelty.** Term search (`fails deliver`, `cnsfails`, `continuous net settlement`, `NSCC`) finds only this candidate in recipes, registry, ledger and downstream. The type, instrument and archive queries return 0/0/0. `novelty.py --url` crashed on an unrelated malformed corpus URL ("Invalid IPv6 URL"), so I grepped by hand and found no other recipe using the SEC fails-to-deliver files.
