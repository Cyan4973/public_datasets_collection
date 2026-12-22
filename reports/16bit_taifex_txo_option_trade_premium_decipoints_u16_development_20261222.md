# TAIFEX TXO option execution premium uint16 development

## Outcome

Accepted `taifex_txo_option_trade_premium_decipoints_u16` after one repair cycle.

This is the first option-premium family at any width, locally or downstream. It differs from the accepted `taifex_mtx_front_month_trade_price_points_u16`:
- MTX: one front-month futures contract, a narrow random walk at tick 1, data.gov.tw dataset 20668.
- TXO (this recipe): the full options chain of the TAIEX index, from data.gov.tw dataset 20671. It holds about 900–1,560 series per day, each a time-ordered premium stream, on a piecewise 5-band tick schedule from 0.1 pt to 6550 pt.

The first round was sent back for repair. The source file lists every execution once per side (column 成交數量(B or S)), so about 60% of emitted values were side echoes. The repair collapses each same-series/same-second/same-price run of per-side rows to one value. A run whose quantity sum is odd is fatal.

## Source and rights

- Source: TAIFEX "previous 30 trading days" per-trade options files, `https://www.taifex.com.tw/file/taifex/Dailydownload/OptionsDailydownloadCSV/OptionsDaily_YYYY_MM_DD.zip`, CSV variant, one member CSV per zip.
- Realized window: 30 trading days, 2026-11-11 .. 2026-12-22, 53,984,535 zip bytes. Each zip's SHA-256, size, Last-Modified and member name/size/CRC-32 are pinned in `downloads/<id>/sources.tsv`. The window rolls, so this exact day set cannot be fetched again; the accepted MTX recipe has the same property.
- License: Open Government Data License v1 (Taiwan).
  - data.gov.tw dataset 20671 (A45020000D-000437, 每日選擇權每筆成交資料) declares license `1`, pointing to data.gov.tw/license.
  - Its nine resource fields are exactly the CSV columns.
  - The TAIFEX terms of use (§三) exempt website data that TAIFEX has authorized data.gov.tw to offer.
  - The README and manifest carry the attribution and a modification notice.

## Shape and conversion

Natural record: one TAIFEX trading-day options per-trade file (preceding after-hours session plus regular session). One sample is that day's TXO stream in native file order: grouped by series, time-ordered within each series, no sorting.

Steps:
1. Keep rows with product `TXO`.
2. Validate expiry format, call/put, quantity, auction flag and session/date labelling. Any violation is fatal.
3. Parse the premium exactly (`Decimal × 10`). It must sit on the TXO tick schedule (0.1 / 0.5 / 1 / 5 / 10 pt); off-lattice values are fatal.
4. Collapse each maximal run of consecutive rows with equal (expiry, strike, C/P, date, time, premium) to one value. The run's quantity sum must be even.
5. Drop and count runs above 6553.5 pt; never clip them.
6. Write the values as uint16 little-endian.

Spread rows: 0. Series reappearances: 0. Within-series inversions: 0.

## Accepted output

- TXO rows: 19,951,192, collapsed to 7,806,944 per-side runs.
- Over-range runs dropped: 895 (2,032 rows). In 35 series on 9 days, only some prints are over range, so those series keep their other prints with gaps.
- Primary samples: 30
- Primary values: 7,806,049
- Primary bytes: 15,612,098
- Values per sample: min 133,482, median 230,241, max 481,935
- Value range: 1..65500 deci-points; 930–1,200 distinct values per day
- Zero-step share: 0.159–0.280; mode share ≤ 0.67%
- Strict v2: OK. Nearest is local `isric_soilgrids_clay_i16` (fdist 0.179, d_bf 0.105, c_top3 0.105, not a clone). Best bf 3.74, gap +0.11%.

## Judge checks

- `gate.py` PASS, no warnings.
- `verify.sh` run by the judge: exit 0. All 30 samples re-derived byte for byte by the independent csv.reader / integer-split / groupby path. Run, over-range and contract counts equal the index.
- `build.latest.log` shows `selftest ok`. `build.sh` and the script make no network calls.
- Bytes, all 30 samples read with `struct`: 0 values off the tick lattice, zero-step 0.16–0.28, period-2 echo share ≈1–2%, the upper byte genuinely used.
- Independent re-derivation with judge-written code on 2026-11-24, 12-18 and 12-21: exact match. Run structure: 0 single-row runs, 0 odd sums, about 97% of runs split into two equal-quantity halves.
- Official-volume cross-check: the index's 2026-12-21 contracts (140,708 regular + 97,985 after-hours) equal TXO Volume summed from TAIFEX OpenAPI `DailyMarketReportOpt`, fetched by the judge on 2026-12-22.
- Rights: the data.gov.tw 20671 API (license `1`), the OGDL v1 text and the TAIFEX userTerms §三 exception were all opened by the judge.
- Novelty: `novelty.py --terms`, `--vocabulary` and `--type/--instrument/--archive` show no option-premium family. `novelty.py --url` crashes on an unrelated malformed URL in an existing recipe (a tooling bug); a manual grep found no other recipe or ledger entry with OptionsDaily, dataset 20671 or dlOptPrevious30Days.
- Documentation: the stale "separate same-second prints / genuine ~70% zero steps" claims are gone. The README states the per-side reading and the official-volume cross-check.
- Residual caveats, accepted:
  - One value is one per-second execution print of a series, not one fill.
  - Series boundaries show only as jumps.
  - The premium spans five tick bands of one product's exchange-defined schedule. This is judged one regime, the native price space of one options chain, not a multi-instrument bundle.
  - The sample boundary is the published daily file. The per-series blocks are rows of that table, not separately published records.
