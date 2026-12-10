# SEC MIDAS per-security-day order-cancel message counts uint32 development

## Outcome

Accepted `sec_midas_stock_day_cancel_messages_u32`. It holds the `Cancels` column of every quarterly SEC MIDAS **Metrics by Individual Security** release, 2012 Q1 to 2026 Q3.

Each value is the number of full or partial order-cancel messages that the SEC's Market Information Data Analytics System (MIDAS) saw on the exchange direct feeds for one US-listed stock or ETF on one trading day.

This is the first US-equity market-microstructure material in the corpus. The existing market families are Binance crypto prices, quantities and OHLCV bars. The existing SEC recipes are EDGAR financial-statement and submission data.

## Source and rights

- Source page: https://www.sec.gov/data-research/sec-markets-data/marketstructuredata-security
- Files: 59 quarterly zips, 1,030,703,522 bytes in total. `resources.tsv` pins each zip's URL, Content-Length, Last-Modified, CSV member and SHA-256. The download's listing cross-check gave listing_links=59 and pinned=59, with 0 differences either way.
- Quirks:
  - 2012 Q1 is named `individual_security_2012_q10.zip`; it contains `q1_2012_all.csv` with dates 20120103..20120330.
  - 2019 Q4 is hosted under `/files/node/add/data_distribution/`.
  - 2014 Q2 wraps a stored inner zip.
- Rights: SEC staff product, a US federal work. The sec.gov policy page (https://www.sec.gov/privacy, "Website Dissemination") says: "Information presented on sec.gov is considered public information and may be copied or further distributed by users of the web site without the SEC's permission. Please consider appropriate citation to the SEC as the source." `download.sh` saves the page and fails if the clause disappears. This is consistent with the accepted `sec_fsd_2015q1_2024q4_numeric_values_i64`.
- Access: anonymous HTTPS with a declared User-Agent. No credentials and no personal data.

## Shape and conversion

- Natural record: one quarterly release CSV (`qN_YYYY_all.csv`). Rows are ordered by date, then ticker, about 5,000 securities by 60–64 trading days.
- One sample per quarter: the Cancels column in native row order, with no re-sorting, concatenation or sharding.
- Parsing: `Cancels` and `Date` are found by header name. All 59 headers match the 19-column reference. Tokens are plain integers or integer-valued floats (`151289.0`); any other fraction is fatal. Values must lie in 0..2^32-1 and are packed explicitly little-endian.
- Missing values:
  - 2016 Q1 has 142 rows with all metric cells empty. They are dropped and counted (`missing_cancels_rows`).
  - Two cells hold `-1`: 2012 Q3 TRIO 20120906 and 2012 Q4 EAGL 20121129. A count cannot be negative, so they are dropped and counted (`invalid_sentinel_rows`).
  - Any other negative value is fatal, as is a quarter with more than 1% of rows dropped. Nothing is zero-filled.
- Feed-coverage changes are documented as part of the real series: NYSE Integrated Feed from May 2017, all NYSE symbols from 9 April 2018, and MEMX/MIAX in later READMEs. The Cancels definition is unchanged throughout.
- No other column is emitted. LitTrades, Hidden and OddLots would be hollow at u32; ranks and volumes are different quantities.

## Accepted output

- Primary samples: 59, the whole published population, 2012 Q1 to 2026 Q3
- Source rows: 22,792,024
- Primary values: 22,791,880 (142 missing and 2 invalid cells dropped)
- Primary bytes: 91,167,520
- Smallest sample: 290,399 values (2013 Q1)
- Median sample: 357,546 values
- Largest sample: 586,427 values (2026 Q3)
- Global min / max: 0 / 104,961,634
- Per-quarter medians: 13,769–40,111. Per-quarter maxima: 7.03M–104.96M.
- Share of values above 65,535: 30.34%
- Aggregate decoded SHA-256: `0df11ffa16f06bedbe0fc73028c590b902d6510ff70e60fc4454d50ea934e8d9`
- zlsim: OK. Nearest family is `zenodo_gridgnosis_pmu_voltage_magnitude_f32:cyprus_pmu_phase_voltage_magnitude_f32` at distance 0.0826, compression loss 0.124. Mode share 0.0005.

## Judge checks

- Gate: `python3 tools/autocollect/gate.py staging/sec_midas_stock_day_cancel_messages_u32`, PASS with no warnings.
- Reproducibility: I ran `bash staging/.../verify.sh` myself (about 89 s). It reported verify_ok, and its aggregate SHA-256 matches `build_totals` in `build.latest.log`. `build.sh` reads only `$DATA_ROOT/downloads`. Verify re-derives every sample with a second parser (whole-member decode, its own line split, `Decimal`) and compares bytes, counts, index statistics and manifest totals.
- Bytes (struct, from `/tmp/autocollect/...`):
  - 2013_q1, 2016_q1 and 2026_q3 match the raw CSV rows exactly in file order (e.g. 375393, 348576, 3356, … for 2013 Q1).
  - Nonzero share by byte lane is about 0.996 / 0.96–0.99 / 0.22–0.35 / ~0, so uint32 is honest. The maximum exceeds 2^24, and there is no narrower honest width.
  - The most common value is ≤0.03% of a sample. Zeros are 10–38 per sample, adjacent-equal pairs are ≤0.01%, and each sample has 110k–222k distinct values.
  - Distinct dates per quarter match the US trading calendar (e.g. 2025 Q1 = 60, including the 2025-01-09 closure).
- Source quirks inspected:
  - Both `-1` rows are real source cells from thinly traded names (2 and 5 trades).
  - The 142 blank 2016 Q1 rows have every metric empty.
  - A full scan found 1,031 duplicated (date, ticker) rows across all quarters (0.0045%; 356 of them in 2025 Q4). They differ only in a blank McapRank and carry identical Cancels. They are kept as published, which is negligible and consistent with collecting rather than preparing.
- Homogeneity: the README defines Cancels identically in 2012 Q1, 2017 Q2 and 2026 Q3 ("Count of all cancel messages, either full or partial, for all exchanges"). Stocks and ETFs (38%) share each file and the same quantity.
- Rights: I read the Website Dissemination clause verbatim in the saved `sec_privacy.html`. No secrets in any script; the grep hits are only variable names.
- Novelty: I ran `novelty.py --url` on both SEC paths and `--terms` with midas/cancels/market structure/oddlot/individual_security/nasdaq/order book/equities/stock exchange/taq. The only matches are self, unrelated EDGAR recipes on the same host, and substring noise. The `--type/--instrument/--archive` breadth keys return 0/0/0. Labelled `new_source`.
- Residual risk: SEC re-posts recent quarters (2025 Q4 and 2026 Q1/Q2 were re-posted in 2026), so 2026 Q3 may change. The pinned SHA-256 makes `download.sh` fail loudly, and a re-pin would be needed.
