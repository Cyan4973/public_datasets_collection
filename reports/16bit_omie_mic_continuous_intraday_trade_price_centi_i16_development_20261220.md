# OMIE continuous-intraday trade price int16 development

## Outcome

Accepted `omie_mic_continuous_intraday_trade_price_centi_i16` after one documentation-only repair cycle.

It holds the execution price of every continuous-intraday trade on the Iberian (OMIE) segment of the European SIDC/XBID market, over the quarter-hour-product era. There is one sample per trading day, stored as exact signed euro-cents in int16.

It is distinct from the accepted `omie_mibel_dayahead_offer_curve_price_centi_i32`:

- That recipe holds day-ahead auction bid ladders (`curva_pbc_uof`) at 32 bits.
- This recipe holds executed matches of the continuous market: a different publication (`trades`), a different matching process and a different width.

No continuous-intraday or electricity trade-price family exists at any width, locally or downstream.

The first judge pass found sound bytes but a false structural claim: the docs said file order is grouped by contract. The repair corrected the manifest and README with figures measured on all kept days. It also added an index-only `contract_switch_fraction` field, which verify recomputes and bounds. Sample bytes are unchanged.

## Source and rights

- **Source:** OMIE file access, Mercado Intradiario Continuo / 2. Programas / Transacciones realizadas en el mercado intradiario continuo (`realdir=trades`).
- **Files:** 18 monthly zips, `trades_202503.zip` .. `trades_202608.zip`, 286,626,904 bytes. Each zip's size, listing epoch and sha256 are pinned in `sources.tsv` and enforced by download, build and verify.
- **Access:** anonymous HTTPS. The server ignores Range, so zips are fetched whole into a fresh `.part`, size-checked, then semantically validated.
- **Window end:** `trades_202609.zip` holds only trading days 2026-09-01..21 upstream, so the window ends at 202608.
- **Licence:** `LicenseRef-OMIE-Aviso-Legal`. "la Información de carácter público y gratuito puede ser utilizada libremente, siempre que se respete íntegramente su contenido original […] se debe citar la fuente". This is the same reading accepted for the OMIE day-ahead recipe. Prices are unaltered (exact integer re-encoding) and the citation is carried in the manifest.
- **Safety:** rows carry company agent and unit codes. Only `Precio` is emitted.

## Shape and conversion

- **Natural record:** one trading-day member `trades_YYYYMMDD.<version>`, highest version; every month in the window has version 1 only.
- **Execution window:** the file for Fecha D holds trades executed from about 22:20 on D-1 to about 22:00 on D, on contracts delivering on D, or on D+1 from about 15:20.
- **File order:** native order, approximately execution-time order. It interleaves about 192 quarter-hour contracts.
- **Encoding:** `Precio` (two decimals, decimal comma, `.` thousands separator, bare `0` for zero) becomes the integer cents exactly. No offset, clipping or rescaling. Stored as int16 little-endian.
- **Era:** 2025-03-19..2026-08-31, quarter-hour products only. Earlier days are hourly-only and 2025-03-18 is mixed; neither is collected.
- **Exclusion:** a day with any price outside ±327.67 EUR/MWh is excluded whole: 25 of 530 days with a file (4.72 %, 1,393,888 trades). They are listed in `int16_excluded_trading_days`. Build and verify fail above 5 %.
- **Grouped days:** 2 days (2026-04-06, re-issued upstream 2026-07-20, and 2026-07-31) are published contract-grouped. They are complete tapes over the normal window, kept as published, documented, and capped by verify (5 or fewer grouped days).

## Accepted output

- Era calendar days: 531. With a file: 530 (2025-04-29 is missing upstream, the day after the Iberian blackout).
- Excluded for int16: 25 days (4.72 %).
- Primary samples: 505
- Primary values: 26,120,742
- Primary bytes: 52,241,484
- Values per sample: min 14,123, median 50,897, max 117,354
- Global range: -32294..31995 cents. 89.73 % outside int8. Top value fraction 2.08 %.
- `contract_switch_fraction`: min 0.002231, median 0.585567, max 0.696384
- Strict v2: STRONG, best_bf 1.6648, top op `zl.sparse_num`, gap -1.51 %. Nearest family `nasa_pds_msl_sam_tls_laser_scans_i16` (fdist 0.444, d_bf 0.243, c_top3 0.274).

## Judge checks

- **Gate:** `gate.py` PASS (widths=[16], no warnings).
- **verify.sh:** I re-ran it myself: VERIFY OK (2m25s), an independent csv.reader re-derivation that byte-compares all 505 samples.
- **Index integrity:** all 505 index sha256 and size entries match the files. Totals match the pre-repair build, so the bytes are unchanged.
- **Bytes:** I unpacked 13 samples with `struct '<h'`. Ranges, seasonal medians, negative and zero mass (solar hours) and zlib 1.42-2.96 fit genuine EUR/MWh trade prices. No day has one value at or above 80 %.
- **Repair facts:** I re-measured every new documented figure on all 505 kept days from the raw zips:
  - time step-backs: median 1.93 %
  - contracts: 96..196, median 192
  - switch fraction: median 58.56 %, 5-95 % range 49.6-65.5 %
  - grouped days: exactly 2026-04-06 and 2026-07-31
  - adjacent same price: 29.5 %; same contract and same second: 23.3 %
  - first/last execution: medians 22:20 and 21:59:45
  - next-day delivery: from about 15:20
  - 481 disjoint consecutive pairs, median gap 20 min

  Two cosmetic slips, not blocking: the README exception list omits the late 23:52 start on 2025-03-24, and one boundary count is off by one from rounding.
- **Licence:** I read the saved `aviso_legal.html`. The free-use and citation clauses are present, and the precedent recipe is accepted in `attempts/dataset_status.tsv`.
- **Novelty:** `novelty.py --terms`, `--vocabulary` and `--type/--instrument/--archive` found only the OMIE day-ahead i32 recipe. `--url` crashes on another recipe's malformed URL, so I grepped for `omie.es` instead; it appears only in the two OMIE recipes.
