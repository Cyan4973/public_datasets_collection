# taifex_mtx_front_month_trade_price_points_u16

Every executed trade price of the front monthly **Mini-TAIEX futures (MTX)**
contract on the Taiwan Futures Exchange, in integer TAIEX index points, one
uint16 little-endian sample per trading day (night session, then day session,
in exchange print order).

Attribution: 臺灣期貨交易所 (Taiwan Futures Exchange), 每日期貨每筆成交資料,
data.gov.tw dataset 20668, Open Government Data License v1
(<https://data.gov.tw/license>). Modification: only the price of MTX
front-month prints is kept and serialized as uint16.

## License evidence

- `https://data.gov.tw/api/v2/rest/dataset/20668` (checked 2026-12-21):
  title 每日期貨每筆成交資料, publisher contact opendata@taifex.com.tw,
  `license: 1`, notes `授權說明網址: http://data.gov.tw/license`, description
  "本資料為臺灣期貨交易所網站上公布之我國期貨集中交易市場，包含各期貨商品之每日每筆成交資料".
  The described object is the per-trade data published on the TAIFEX website,
  i.e. the `Daily_YYYY_MM_DD.zip` files used here (same nine columns as the
  data.gov.tw CSV resource, which itself only serves the latest day).
- Open Government Data License v1: use "不限目的、時間及地域、非專屬、不可撤回、免授權金",
  including reproduction, distribution, public transmission, editing and
  adaptation; sublicensing allowed; obligation: attribution.
- TAIFEX site terms of use, <https://www.taifex.com.tw/cht/edu/userTerms>
  (使用條款, linked from the listing page footer; checked 2026-12-21).
  §三 智慧財產權聲明 reserves all site content (including 檔案、資訊、資料) to
  TAIFEX or other right holders, and forbids use, modification, reproduction
  or distribution without consent. It has one explicit exception, quoted verbatim:
  '但臺灣期貨交易所已授權「政府資料開放平臺」（https://data.gov.tw）提供公眾使用之本網站資料，不在此限'.
  data.gov.tw dataset 20668 describes exactly this website data
  ('本資料為臺灣期貨交易所網站上公布之…每日每筆成交資料'). The
  `Daily_YYYY_MM_DD.zip` per-trade files therefore fall under that exception
  and are governed by OGDL-TW v1, which allows editing, adaptation and
  selection with attribution. The terms' next sentence, which requires prior
  written consent and data integrity ('不得任意增刪'), covers site content
  outside that exception. Even so, the prices are kept unaltered and the
  attribution above is carried.

## Source and rolling window

- Listing: <https://www.taifex.com.tw/cht/3/dlFutPrevious30DaysSalesData>
  links the latest ~30 trading days, each in two variants; the CSV variant
  `https://www.taifex.com.tw/file/taifex/Dailydownload/DailydownloadCSV/Daily_YYYY_MM_DD.zip`
  is used.
- **Only a rolling ~30-trading-day window is served.** Older names redirect to
  a 402-byte HTML page (HTTP 200, e.g. `Daily_2026_11_10.zip` on 2026-12-21).
  `download.sh` discovers the dates at run time, and the realized day set
  (size, SHA-256, Last-Modified, member name/size/CRC-32 per zip) is recorded
  in `downloads/<id>/sources.tsv`. **That exact day set cannot be fetched
  again later**; a later re-run yields a different (equally valid) window.
  Zips already present from an earlier run are re-validated and kept.
- The newest listed date can be an interim night-only file (e.g. on
  2026-12-22 09:24 Taipei, `Daily_2026_12_22.zip` was 648,132 bytes,
  Last-Modified 2026-12-21 21:10 UTC, prints up to 04:59:59). `download.sh`
  skips any zip whose Last-Modified precedes 06:00 UTC of its date (the day
  session closes 13:45 Taipei = 05:45 UTC; complete files are written about
  08:40 UTC), and `check-download` removes any file whose front month lacks
  day-session prints up to at least 13:25.
- Each zip (2.2-3.8 MB) has one member `Daily_YYYY_MM_DD.csv` (55-77 MB),
  holding all futures prints of the trading day, including the preceding
  night session. The header is Big5/cp950 (decoded utf-8-sig first, cp950
  fallback); rows are ASCII, padded with spaces:

      成交日期,商品代號,到期月份(週別),成交時間,成交價格,成交數量(B+S),近月價格,遠月價格,開盤集合競價
      20261218,MTX    ,202701     ,150000,38652,10,-,-,*

## Selection and conversion

1. Keep rows with `商品代號.strip() == "MTX"`. TX (large) and TMF (micro)
   trade on the same index-point lattice. They are statistically redundant
   siblings, so they are not emitted.
2. Keep `到期月份(週別).strip()` matching `^\d{6}$` (monthly). Weekly expiries
   (`202612W4`) and calendar spreads (`202701/202702`, `202612W4/202701`) are
   dropped. Spread rows must carry numeric near/far leg prices, and monthly rows
   must show `-` there. Anything else is fatal.
3. Front month = the monthly expiry with the most prints in the file (ties
   go to the earlier expiry). Exactly one expiry per sample. `verify.sh` also
   reports any day where this differs from the nearest monthly expiry (0 on
   the probe files).
4. Session and date labelling: `成交日期` is the calendar date of the print.
   Night prints 15:00:00-23:59:59 carry the previous trading day's date D0,
   and prints 00:00:00-05:00:00 carry D0+1 (on a Monday file: Friday, then
   Saturday). Day prints 08:45:00-13:45:00 carry the trading day. Any other
   combination is fatal.
5. Order: file order is kept. On the probe files (2026-12-16, -18, -21),
   `(成交日期, 成交時間)` is non-decreasing for the front month (the only
   time-of-day decrease is the midnight wrap). If a file were out of order,
   the rows would be stably sorted by (date, time) and the count recorded in
   `build_stats.json` as `order_inversions_sorted`.
6. Price `成交價格` must be a plain decimal integer in 20000..65535. Decimals,
   blanks, zero or values out of band are fatal. Opening-auction prints
   (`開盤集合競價 = '*'`) are real trades and stay in the stream. Quantity is
   not emitted.
7. The prices are written as uint16 LE to
   `samples/<id>/mtx_front_month_trade_price_points_u16/MTX_<trading date>_<expiry>.u16`.
   The index rows add the trading date, expiry, source SHA-256, min/max,
   first/last print and the sample SHA-256.

## Roll days

Monthly MTX contracts expire on the third Wednesday, and the expiring
contract stops trading at 13:30 on that day. In the 2026-11-11..2026-12-21
window the expiry days are 2026-11-18 (202611) and 2026-12-16 (202612).
On the 2026-12-16 probe file, the expiring 202612 contract had 192,984
prints against 108,080 for 202701, so 202612 is that day's sample
(`MTX_20261216_202612.u16`, last print 13:29:59). From 2026-12-17 the
front month is 202701. The build log and `build_stats.json` list the pick
for every day (`front-month picks:` line).

On 2026-11-18 (202611 expiry) the expiring 202611 contract had 256,885
prints against 133,334 for 202612, so 202611 is that day's sample (last
print 13:29:59). The front month (by print count) matched the nearest
monthly expiry on all 29 days (`verify.sh`: 0 days differ).

## Realized build (download 2026-12-21, build 2026-12-21)

The listing held 30 dates, 2026-11-11 .. 2026-12-22. `Daily_2026_12_22.zip`
was skipped because its Last-Modified (2026-12-21 21:10:26 UTC) is before the
day session closed, so it was a night-only interim file. 29 zips (93,437,641
bytes) were fetched and validated. Every file needed 0 order inversions to be
sorted (`order_inversions_sorted = 0`): file order is chronological.

| trading day | front expiry | prints | min-max | first print | last print |
|---|---|---|---|---|---|
| 2026-11-11 | 202611 | 290,681 | 42,042-44,239 | 20261110 150000 | 20261111 134459 |
| 2026-11-12 | 202611 | 264,517 | 43,060-44,910 | 20261111 150000 | 20261112 134459 |
| 2026-11-13 | 202611 | 329,562 | 42,365-44,824 | 20261112 150000 | 20261113 134500 |
| 2026-11-16 | 202611 | 330,894 | 40,718-44,422 | 20261113 150000 | 20261116 134459 |
| 2026-11-17 | 202611 | 349,263 | 39,767-41,832 | 20261116 150000 | 20261117 134459 |
| 2026-11-18 | 202611 | 256,885 | 39,010-41,210 | 20261117 150000 | 20261118 132959 |
| 2026-11-19 | 202612 | 345,355 | 38,389-40,691 | 20261118 150000 | 20261119 134500 |
| 2026-11-20 | 202612 | 392,520 | 35,560-39,766 | 20261119 150000 | 20261120 134500 |
| 2026-11-23 | 202612 | 433,457 | 33,716-37,118 | 20261120 150000 | 20261123 134459 |
| 2026-11-24 | 202612 | 208,471 | 36,284-40,324 | 20261123 150000 | 20261124 134455 |
| 2026-11-25 | 202612 | 462,243 | 36,500-40,980 | 20261124 150000 | 20261125 134500 |
| 2026-11-26 | 202612 | 379,706 | 35,933-39,686 | 20261125 150000 | 20261126 134459 |
| 2026-11-27 | 202612 | 168,378 | 39,005-39,654 | 20261126 150000 | 20261127 134459 |
| 2026-11-30 | 202612 | 257,242 | 38,477-41,307 | 20261127 150000 | 20261130 134459 |
| 2026-12-01 | 202612 | 229,231 | 40,909-42,342 | 20261130 150000 | 20261201 134459 |
| 2026-12-02 | 202612 | 255,943 | 41,006-42,539 | 20261201 150000 | 20261202 134459 |
| 2026-12-03 | 202612 | 212,721 | 40,830-42,295 | 20261202 150000 | 20261203 134459 |
| 2026-12-04 | 202612 | 303,075 | 40,610-42,572 | 20261203 150000 | 20261204 134459 |
| 2026-12-07 | 202612 | 298,633 | 38,853-41,170 | 20261204 150000 | 20261207 134459 |
| 2026-12-08 | 202612 | 236,203 | 38,315-39,393 | 20261207 150000 | 20261208 134459 |
| 2026-12-09 | 202612 | 200,929 | 38,277-39,160 | 20261208 150000 | 20261209 134459 |
| 2026-12-10 | 202612 | 234,574 | 38,530-39,750 | 20261209 150000 | 20261210 134500 |
| 2026-12-11 | 202612 | 274,223 | 36,480-39,453 | 20261210 150000 | 20261211 134500 |
| 2026-12-14 | 202612 | 227,340 | 36,180-37,822 | 20261211 150000 | 20261214 134459 |
| 2026-12-15 | 202612 | 212,758 | 35,963-37,720 | 20261214 150000 | 20261215 134459 |
| 2026-12-16 | 202612 | 192,984 | 34,811-36,899 | 20261215 150000 | 20261216 132959 |
| 2026-12-17 | 202701 | 209,399 | 36,787-38,570 | 20261216 150000 | 20261217 134459 |
| 2026-12-18 | 202701 | 234,671 | 38,402-40,109 | 20261217 150000 | 20261218 134459 |
| 2026-12-21 | 202701 | 203,486 | 38,652-39,966 | 20261218 150000 | 20261221 134500 |

**2026-11-24 is a limit-locked day, and the data is real.** In the night
session of 2026-11-23 the 202612 contract rallied from about 36,600 to
40,324, which is +10% over the reference price and so the daily price limit.
The lock began during the 09h hour, and the contract traded at that price cap
for the rest of the day session. The 8,542 day prints in the 08h hour ranged
39,960-40,315, with none at the limit. In the 09h hour, 1,068 of 2,363 prints
were at 40,324. Every print from 10h on (246 / 1,279 / 35 / 117 per hour) was
at 40,324. In total 2,745 day prints were at the limit. The sample's 7,077
prints at 40,324 (7,077 / 208,471 = 3.39% mode share) also include 4,332 night-session prints at
the cap. So this sample has only 12,582 day-session prints against 167,983 in the
night evening, and its mode share is 3.4% (the highest in the set). It is
kept as a genuine market regime: nothing was filled or clipped.

## Probe statistics (3 days)

| day | front | prints | range | repeat steps |
|---|---|---|---|---|
| 2026-12-16 | 202612 | 192,984 | 34,811-36,899 | 29.0% |
| 2026-12-18 | 202701 | 234,671 | 38,402-40,109 | 33.6% |
| 2026-12-21 | 202701 | 203,486 | 38,652-39,966 | 31.4% |

A Strict v2 pre-gate (`zlsim.py gate`) on these three days gave verdict OK:
nearest family `bro_gld_groundwater_level_logger_mm_i16` (fdist 0.31, d_bf
0.18), best_bf 5.15 (zl.delta_int), production gap +0.22%. The OMIE
intraday price and FuelWatch price families were not among the nearest
neighbours.

## Scope

Realized: 29 trading days (2026-11-11 .. 2026-12-21), 7,995,344 prints,
15,990,688 bytes of primary output. Prints per day run from 168,378 to
462,243 (median 256,885), and distinct values per day from 650 to 4,422.
Repeat-step share is 23-34% and the largest mode share is 3.4%. This came
from 93.4 MB of zips, which is the whole population the source offers at
one time. Prices span 33,716-44,910, so uint16 has ample headroom. A later
re-run yields a different window of similar size.

Full-output Strict v2 check (`zlsim.py gate`): verdict OK, best_bf 5.00
(zl.delta_int), production gap -0.85%. The nearest families are
`contact_engineering_nanoscope_afm_height_codes_i16` (fdist 0.31, d_bf
0.23) and `bro_gld_groundwater_level_logger_mm_i16` (fdist 0.32, d_bf
0.15); `tr_ood:gb_system_frequency_1s_mhz_u16` is at fdist 0.61. None is a
clone.

## Files

- `download.sh`: listing, range probes, resumable fetch, `check-download`
  validation, `sources.tsv`.
- `build.sh`: runs the selftest, then builds samples, the index and
  `filtered/<id>/build_stats.json`.
- `verify.sh`: independent csv-module re-derivation, compared byte-exact;
  checks index, degeneracy, floors and manifest scope.
- `scripts/taifex_mtx.py`: all of the above logic, including the synthetic
  selftest.
