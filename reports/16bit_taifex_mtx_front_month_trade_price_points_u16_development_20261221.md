# TAIFEX Mini-TAIEX futures front-month trade price uint16 development

## Outcome

Accepted `taifex_mtx_front_month_trade_price_points_u16`. It collects every executed trade price of the front monthly Mini-TAIEX futures contract (MTX) on the Taiwan Futures Exchange. Values are native integer TAIEX index points on the 1-point tick lattice, one uint16 little-endian sample per TAIFEX trading-day file: the night session, then the day session, in exchange print order.

This is the first exchange-futures trade-price family on an integer index-point lattice. The trade-tick modality already exists:
- Binance aggTrades at 64 bits (float prices);
- OMIE continuous-intraday electricity trade prices at i16 (signed euro-cents).

The source (TAIFEX) and this quantity are new, so the novelty kind is `new_source`.

The first judge round asked for a documentation-only repair: a false rights sentence and ambiguous limit-day figures. Both are fixed, and the sample bytes did not change.

## Source and rights

- Source: TAIFEX "previous 30 trading days" per-trade futures files, `https://www.taifex.com.tw/file/taifex/Dailydownload/DailydownloadCSV/Daily_YYYY_MM_DD.zip`. Dates are discovered from `https://www.taifex.com.tw/cht/3/dlFutPrevious30DaysSalesData`.
- Open-data record: data.gov.tw dataset 20668 每日期貨每筆成交資料 (identifier A45020000D-000434, publisher TAIFEX/SFB, cost free, license `1`). Its description reads "本資料為臺灣期貨交易所網站上公布之…每日每筆成交資料".
- License: Taiwan Open Government Data License v1. It allows use for any purpose, including reproduction, distribution, editing, adaptation and sublicensing. Attribution is the only obligation, and the license is compatible with CC BY 4.0.
- Link to the exact files: the TAIFEX site terms of use (`https://www.taifex.com.tw/cht/edu/userTerms`, §三) reserve site content "但臺灣期貨交易所已授權「政府資料開放平臺」（https://data.gov.tw）提供公眾使用之本網站資料，不在此限". The Daily zips are that authorized website data.
- Downloaded: 29 zips, 93,437,641 bytes. Size, SHA-256, Last-Modified and member CRC-32 are pinned in `downloads/<id>/sources.tsv`.
- Rolling window: TAIFEX serves only about 30 trading days. This exact day set cannot be fetched again, and a re-run yields a different window of similar size.

## Shape and conversion

Each zip holds one CSV, `Daily_YYYY_MM_DD.csv` (55-77 MB), with all futures prints of one trading day, including the preceding night session.

Filtering:
- Kept: rows with product `MTX` and a monthly expiry `^\d{6}$`.
- Dropped: weekly expiries, calendar spreads and deferred months.
- Front month: the monthly expiry with the most prints. It equals the nearest monthly expiry on all 29 days. On the expiry days (11-18, 12-16) the expiring contract is kept up to 13:29:59.
- Excluded siblings: TX and TMF, which trade on the same lattice.

Checks and output:
- Session and date labels are validated.
- File order is kept; no file had any inversion.
- 成交價格 is stored unchanged as uint16 LE. Opening-auction prints stay in the stream.
- No helper series and no container bytes.

2026-11-24 is a genuine limit-up day, capped at 40,324. 7,077 prints sit at the cap (3.39%, the highest mode share in the set): 4,332 from the night session and 2,745 from the day session.

## Accepted output

- Primary samples: 29 trading days (2026-11-11 .. 2026-12-21)
- Primary values: 7,995,344
- Primary bytes: 15,990,688
- Minimum sample: 168,378 values (2026-11-27)
- Median sample: 256,885 values
- Maximum sample: 462,243 values (2026-11-25)
- Value range: 33,716 .. 44,910 index points
- Distinct values per day: 650 .. 4,422
- Zero-step share: 23.0% .. 33.6%
- Strict v2: OK
  - best_bf 4.998 (`zl.delta_int`), production gap -0.85%
  - nearest family: `contact_engineering_nanoscope_afm_height_codes_i16` (fdist 0.314, d_bf 0.23)
  - no redundant, sibling, fill or interleave flags

## Judge checks

- `gate.py staging/taifex_mtx_front_month_trade_price_points_u16`: PASS, no warnings.
- `verify.sh`, run by me: verify ok in 52 s. It re-derives every sample through a separate csv.reader path and compares byte for byte. 0 days had front month ≠ nearest expiry.
- `build.sh` / `taifex_mtx.py build` reads only local zips listed in sources.tsv and rechecks their SHA-256 and size. The scripts have no network calls in Python and no credentials.
- Bytes: I unpacked all 29 samples with `struct '<H'` and checked range, high-byte spread, step distribution and that all 29 hashes are distinct. My own raw `bytes.split` parse of the zips matched the samples exactly for 2026-11-11, 11-24 and 12-17.
- Limit-day figures recomputed from the source CSV all match the repaired README:
  - prints by session: evening 167,983, post-midnight 27,906, day 12,582;
  - prints at the cap: 3,278 evening, 1,054 post-midnight, 2,745 day;
  - 08h hour: 8,542 prints, range 39,960-40,315, none at the cap;
  - 09h hour: 1,068 of 2,363 at the cap; every print from 10h on at the cap.
- Rights: I fetched the live data.gov.tw API record, the OGDL-TW v1 text and TAIFEX userTerms §三. The exception quote in the README and manifest is verbatim.
- Novelty:
  - `novelty.py --terms taifex taiex mini-taiex` matches only this candidate.
  - Breadth-key lookups returned 0/0/0.
  - `--url` crashes ('Invalid IPv6 URL', a tool bug), so I grepped manifests, the registry and the audit instead; nothing found.
  - Downstream le-u16 has no price or trade families.
