# SEC MIDAS Market Structure Metrics by Individual Security (2012-2026): Per-Stock-Day Count of Exchange Order Cancel Messages from Direct Feeds, UInt32

- Candidate id: `sec_midas_stock_day_cancel_messages_u32`
- Width: uint32
- Quantity: Cancels: count of all full or partial order-cancel messages for one US-listed security on one trading day, summed over the exchange direct feeds (Arca, Bats/Cboe BYX/BZX, Boston, EDGA, EDGX, Nasdaq, PHLX, MEMX, MIAX, and NYSE from 2017). It is a dimensionless message count measured by the SEC's MIDAS system.
- Source: https://www.sec.gov/data-research/sec-markets-data/marketstructuredata-security
- Resources: https://www.sec.gov/files/opa/data/market-structure/metrics-individual-security/individual_security_2026_q3.zip, https://www.sec.gov/files/opa/data/market-structure/metrics-individual-security/individual_security_2013_q1.zip, https://www.sec.gov/files/node/add/data_distribution/individual_security_2019_q4.zip
- License: US federal government work (SEC); public information, free redistribution
- License evidence: https://www.sec.gov/privacy
- License quote: Website Dissemination: Information presented on sec.gov is considered public information and may be copied or further distributed by users of the web site without the SEC's permission. Please consider appropriate citation to the SEC as the source.
- Natural record: One quarterly MIDAS release file (individual_security_YYYY_qN.zip -> qN_YYYY_all.csv), rows ordered by date then ticker, about 5,000 securities x 63 trading days. One sample is the Cancels column of one quarter in file row order (about 300k-450k values).
- Estimated samples: 58
- Estimated primary values: 22,000,000
- Estimated download bytes: 1,030,703,522
- Estimated primary bytes: 88,000,000
- Decode path: curl each zip with a declared User-Agent (SEC requires one). Python zipfile + csv reads the 'Cancels' column (index 13 in the header 'Date,Security,Ticker,McapRank,...,Cancels,LitTrades,...'), which is written as integer-valued decimals such as '151289.0' in recent files and '375393' in 2013. Assert each value is integral and in 0..2^32-1, then pack as little-endian uint32 with array('I'). Locate the column by header name, not by position, and reject files whose header lacks it.
- Novelty kind: new_source
- Measurement type: exchange_order_message_counts
- Instrument line: SEC MIDAS (Market Information Data Analytics System) aggregation of US equity exchange direct-feed order and trade messages
- Archive collection: sec_midas_market_structure
- Novelty evidence: novelty.py --url .../metrics-individual-security/ --terms midas cancels hidden oddlot: no URL or term match. The only same-host hits are SEC EDGAR financial-statement and submission recipes (sec_fsd_* i64, sec_submissions_*), which are unrelated material. novelty.py --type order_message_counts --archive sec_midas: 0 and 0. Existing market types (trade_ticks, order_book_quotes, market_ohlcv_bars, market_snapshot) are all Binance crypto price/quantity data. None holds exchange order-message activity counts from US equity direct feeds.
- Homogeneity: One quantity (cancel-message count per security-day), one unit, one producer (SEC MIDAS), and one schema, unchanged from 2013 to 2026 (header verified identical in the 2013 Q1 and 2026 Q3 files). Feed-coverage changes (NYSE added May 2017, MEMX/MIAX later) are documented in the README and are part of the real series. Do not mix in other columns: LitTrades, Hidden and OddLots are mostly below 65,535, so as u32 they would be hollow. Keep only Cancels as primary. LitTrades and the rest may be auxiliary at most.
- Risks: (1) Byte-level: heavy-tailed cross-sectional counts could resemble other count families. Sampled values are well spread, though: median 36,514, p99 2.45M, max 39.5M, and 36% above 65,535, so the upper bytes are used. (2) Download is the whole population, about 1.03 GB (59 zips, all HEAD-verified), for about 90 MB kept. The ratio is acceptable because no leaner source exists, but a builder may cap at roughly 2015 onward if the per-candidate byte cap is tight. (3) One listing anomaly: '..._2012_q10.zip' is probably 2012 Q1, so check its contents and dates. 2019 Q4 sits under a different path (/files/node/add/data_distribution/). (4) Ticker set changes each quarter, which is natural. (5) The judge may ask whether a message count is a 'generic entity count' proxy. It is not: cancel-message volume is the primary measured market-microstructure activity that MIDAS exists to report (its basis for cancel-to-trade ratios).
- Probe evidence: 2026-11-30: HEAD on all 59 zips listed on the MIDAS page returned 200, 1,030,703,522 bytes total. Range-read the 2026 Q3 zip's central directory (README.txt + q3_2026_all.csv, 74.8 MB uncompressed) and inflated the first 400 KB: 9,002 rows, Cancels all integral, min 5, median 36,514, p99 2,447,125, max 39,540,437. Header of 2013 Q1 verified identical. README read (field definitions quoted above).

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_222327_268254.jsonl`).
