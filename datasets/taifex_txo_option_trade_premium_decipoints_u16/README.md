# taifex_txo_option_trade_premium_decipoints_u16

The executed premium of every **TAIEX index option (TXO)** series on the
Taiwan Futures Exchange (all strikes, calls and puts, monthly and weekly
expiries), one value per **per-second execution print of one series**, stored
exactly as integer **tenths of an index point**, one uint16 little-endian
sample per trading-day file, in native file order.

Attribution: 臺灣期貨交易所 (Taiwan Futures Exchange), 每日選擇權每筆成交資料,
data.gov.tw dataset 20671, Open Government Data License v1
(<https://data.gov.tw/license>). Modification: only TXO premiums are kept, the
per-side rows of each same-second same-price print of a series are collapsed
to one value, premiums are multiplied exactly by 10 and serialized as uint16;
premiums above 6553.5 points are dropped.

## License evidence

- `https://data.gov.tw/api/v2/rest/dataset/20671` (checked 2026-12-22):
  title 每日選擇權每筆成交資料, identifier A45020000D-000437, `license: "1"`,
  notes `授權說明網址: http://data.gov.tw/license`, description
  "本資料為臺灣期貨交易所網站上公布之我國期貨集中交易市場，包含各選擇權商品之時間價差每日成交資料(臺灣期貨交易所)".
  The resource field list (交易日期, 商品代號, 履約價格, 到期月份(週別), 買賣權別,
  成交時間, 成交價格, 成交數量(BorS), 開盤集合競價) is exactly the nine columns of the
  `OptionsDaily_YYYY_MM_DD.csv` files used here. The data.gov.tw resource URL
  (`taifex_open_data.asp?data_name=OptionsTimeAndSalesData`) serves only the
  latest day. The description says "時間價差" (calendar spread), but the fields
  and the website files are plain per-trade prints, and the probe files have no
  spread rows (see below).
- Open Government Data License v1: use "不限目的、時間及地域、非專屬、不可撤回、免授權金",
  including reproduction, distribution, public transmission, editing and
  adaptation; sublicensing allowed; obligation: attribution.
- TAIFEX site terms of use (<https://www.taifex.com.tw/cht/edu/userTerms>,
  §三 智慧財產權聲明) reserve site content but except
  '臺灣期貨交易所已授權「政府資料開放平臺」（https://data.gov.tw）提供公眾使用之本網站資料'.
  Dataset 20671 is that authorized website data. The license basis is the same
  as for the accepted `taifex_mtx_front_month_trade_price_points_u16`
  (dataset 20668, the futures counterpart).

## Source and rolling window

- Listing: <https://www.taifex.com.tw/cht/3/dlOptPrevious30DaysSalesData>
  links the latest ~30 trading days in two variants. The CSV variant
  `https://www.taifex.com.tw/file/taifex/Dailydownload/OptionsDailydownloadCSV/OptionsDaily_YYYY_MM_DD.zip`
  is used. On 2026-12-22 it listed 30 dates from 2026-11-11 to 2026-12-22,
  totalling 53,984,535 bytes (range-probed; each zip is 0.96-3.2 MB, larger on
  Wednesday/Friday expiry days).
- **Only a rolling ~30-trading-day window is served.** Older names redirect to
  a small HTML page (HTTP 200). `download.sh` discovers the dates at run time,
  checks Content-Type `application/zip`, the size and the `PK\x03\x04` magic,
  and records the realized day set in `downloads/<id>/sources.tsv`: size,
  SHA-256, Last-Modified, and member name/size/CRC-32 of each zip. **That exact
  day set cannot be fetched again later.** A re-run yields a different, equally
  valid window, and zips already present are re-validated and kept.
- Completed files carry a Last-Modified around 08:40-08:55 UTC of the trading
  day (for example 2026-12-18 08:43:21 GMT, and 2026-11-11 08:41:21 GMT).
  `download.sh` skips any zip whose Last-Modified precedes 06:00 UTC of its
  date, because the regular session closes 13:45 Taipei = 05:45 UTC.
  `check-download` also removes any file without regular-session prints up to
  at least 13:25.
- Each zip has exactly one member, `OptionsDaily_YYYY_MM_DD.csv` (155,404,921
  bytes on 2026-12-18 and 159,704,315 bytes on 2026-11-11). It holds all option
  prints of the trading day (TXO plus stock options and other index options),
  including the preceding after-hours session. The header is cp950 and is
  followed by a dashed separator line. Rows are ASCII, padded with spaces:

      成交日期, 商品代號, 履約價格, 到期月份(週別), 買賣權別, 成交時間, 成交價格, 成交數量(B or S), 開盤集合競價
      ---------- ---- ------- ---- ...
      20261218   ,    TXO ,    59800        ,    202703  ,    P     ,    130056  ,    20920    ,    1,

## Selection and conversion (`scripts/taifex_txo.py`)

1. Decode the header as cp950 and require the 9 expected column names after
   stripping. The data rows must be strict ASCII.
2. Keep rows with `商品代號.strip() == "TXO"`. Other option products (stock
   options such as CDO/CCO, TEO/TFO, TGO, etc.) have other price scales and are
   excluded.
3. Drop and count rows whose expiry contains `/` (spread/combination prints;
   there were 0 on both probe days, and the options file has no leg-price
   columns). Any other expiry must match `^\d{6}([WF]\d)?$` (monthly, Wednesday
   weekly `W`, Friday weekly `F`), otherwise the build fails. All expiries,
   strikes, calls and puts are kept.
4. Every kept print must be in the after-hours session (15:00:00-23:59:59
   dated D0 < trading day, 00:00:00-05:00:00 dated D0+1) or the regular
   session (08:45:00-13:45:00 dated the trading day). Anything else is fatal.
5. Premium: `decimal.Decimal(text) * 10` must be an integer >= 1 that sits on
   the TXO tick schedule: 0.1 pt below 10, 0.5 pt for 10-<50, 1 pt for
   50-<500, 5 pt for 500-<1000, and 10 pt from 1000. An off-lattice value or a
   value finer than 0.1 fails the build. Nothing is rounded.
6. **Per-side rows are collapsed.** The TAIFEX options per-trade file lists
   each execution once per side: the quantity column is 成交數量(B or S), and
   the per-session quantity total of TXO rows is exactly 2x the official TXO
   volume. Each maximal run of consecutive TXO rows that share (expiry,
   strike, call/put, date, time, scaled premium) is collapsed to **one**
   value. Quantity and the auction flag are not part of the key, so a run
   that mixes `''` and `*` rows at the same second and price is still one
   value. The run's quantity sum must be even (buy-side plus sell-side rows of
   the same fills), otherwise the build fails. One emitted value is therefore
   one per-second execution print of one series; several fills of a series at
   the same second and price are one value. Distinct seconds at an equal
   premium remain separate values. Per day, `contracts_regular` and
   `contracts_after_hours` = sum(qty)/2 are recorded.
   **Cross-check against the official volume:** for 2026-12-21 the build
   records 140,708 regular and 97,985 after-hours contracts, and
   `https://openapi.taifex.com.tw/v1/DailyMarketReportOpt` (fetched
   2026-12-22) sums the TXO `Volume` to 140,708 (一般) and 97,985 (盤後).
   Across the realized window there were 0 odd-sum runs out of 7,806,944.
7. Premiums above 6553.5 points (> 65535 deci-points) are **dropped and
   counted, never clipped**, per run. The largest kept value is therefore
   6550 pt = 65500. Realized window: 895 of 7,806,944 runs (2,032 of
   19,951,192 TXO rows, 0.010%) were dropped, from 2 to 159 runs per day, in
   2 to 49 series per day. Most affected series (deep in-the-money puts and
   calls) lie wholly above the limit. On 9 of the 30 days, however, 35 series
   straddle 6553.5 points: some of their prints are kept and the over-range
   ones are removed (179 runs, 394 rows). Within those series the kept stream
   therefore has gaps, never altered values. The counts per day and per
   series are in `filtered/<id>/build_stats.json`, and per day in the index
   (`overrange_runs_dropped`, `overrange_rows_dropped`).
8. **Native file order is kept: no sorting.** The file groups prints by
   series (expiry, strike, call/put). Within a series they are time-ordered,
   after-hours first, then regular. On every day each series formed one
   contiguous block, with 0 within-series time inversions (both measured at
   row level and recorded per day).
9. Write the values as uint16 little-endian to
   `samples/<id>/txo_option_trade_premium_decipoints_u16/TXO_<YYYYMMDD>.u16`,
   one file per trading day. The index row also records `trading_date`,
   `source_file`, `source_sha256`, `min`, `max`, `series_count`, `txo_rows`,
   `side_runs_total`, the dropped run/row counts, the contract counts per
   session and the sample `sha256`.

## Verification (`verify.sh`)

`verify.sh` re-derives every sample independently. It reads each row with
`csv.reader` over a cp950 text wrapper and filters it with separately written
code. Prices are parsed by integer string splitting, without Decimal, and the
lattice test is a separate function. The selftest checks that it agrees with
the build-path test on all of 1..65535. The per-side collapse is an
`itertools.groupby` over the parsed records with the same even-sum fatal
check. The re-derived values must match byte for byte, and `txo_rows`,
`side_runs_total`, the over-range run/row counts, the spread count and the
contract counts must match the index. `verify.sh` also checks the index
fields, the source and sample SHA-256s, degeneracy (>= 100 distinct values,
mode share <= 20%, zero-step share <= 50%; a regression to per-side rows,
about 0.68, would fail), that all sample hashes are distinct, that there are
>= 15 samples, the repository floors, and that the manifest
`sample_count`/`total_size_bytes` equal the realized output.

The selftest covers an identical B/S pair (two rows, one value), a [2 | 1,1]
split (three rows, one value), the same price at two different seconds (two
values), a `*`/`''` mixed run, an over-range run, and odd-quantity runs
(single row and [2 | 1]) that are fatal in both paths.

Example days from the realized build:

| day | TXO rows | side runs | values | over-range runs / rows | contracts reg + AH | series | distinct | zero steps | min..max |
|---|---|---|---|---|---|---|---|---|---|
| 2026-11-11 | 1,093,329 | 411,115 | 411,110 | 5 / 11 | 570,228 + 267,747 | 1,419 | 1,031 | 0.181 | 1..60000 |
| 2026-12-18 | 1,063,975 | 399,536 | 399,504 | 32 / 69 | 584,567 + 271,291 | 1,324 | 1,021 | 0.195 | 1..59300 |
| 2026-12-21 | 333,288 | 137,216 | 137,209 | 7 / 14 | 140,708 + 97,985 | 952 | 965 | 0.220 | 3..58000 |

Realized build (download 2026-12-22, 30 trading days 2026-11-11 .. 2026-12-22):
30 samples, 7,806,049 values, 15,612,098 bytes (19,951,192 TXO rows ->
7,806,944 side runs; 37.4% to 42.8% of rows per day survive as values),
133,482 to 481,935 values per day (median 230,241), 889 to 1,560 series per
day, 930 to 1,200 distinct values per day, a zero-step share of 0.159 to
0.280, a mode share of at most 0.67%, 0 spread rows, 0 odd-sum runs, 0
series reappearances and 0 within-series time inversions on every day, and
895 over-range runs (2,032 rows) dropped.

## Homogeneity and novelty

- One product (TXO), one exchange, one unit (0.1 index point) and one tick
  schedule in every sample. Calls and puts and all strikes and expiries are
  kept together, because that is how the exchange file interleaves them and
  they share the generating process and the tick rules. Splitting by call/put
  or expiry would create statistically identical siblings.
- The stream spans about four orders of magnitude of premium (0.1 to ~6550
  points) on a five-band lattice. Most values are 1-500 points, and the
  deep-ITM tail runs up to 6550. This is the native price space of the single
  product. It is not a bundle of instruments with different scales.
- Nearest accepted family: `taifex_mtx_front_month_trade_price_points_u16`
  (same exchange, different data.gov.tw dataset 20668). That one holds
  futures prices in a narrow 33,716-44,910 band at tick 1, i.e. a single
  random walk. This one holds option premiums concatenated across ~1,300-1,400
  series per day: within-series random walks with level jumps at series
  boundaries and a stepped lattice.

## Known caveats

- The rolling window makes the realized day set unrepeatable; `sources.tsv`
  pins it.
- Strike, expiry, call/put and time are not emitted. Series boundaries appear
  only as jumps in the stream.
- One value is one per-second execution print of a series, not one fill:
  several fills of one series at the same second and price (and their buy
  and sell rows) are one value, because the per-side file cannot separate
  them. The remaining 16-28% zero steps are prints of the same series at an
  unchanged premium in different seconds.
- The data.gov.tw description says 時間價差 (calendar spread), but no spread
  rows occur in the window.
