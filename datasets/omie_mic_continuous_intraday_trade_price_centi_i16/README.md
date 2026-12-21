# OMIE continuous intraday (MIC / SIDC-XBID) trades: per-trade price (euro-cents, int16)

This collects the execution price of every continuous-intraday trade on the
Iberian (Spain + Portugal) segment of the European SIDC/XBID market. The
source is OMIE's "Transacciones realizadas en el mercado intradiario
continuo" (`trades`) publication, monthly zips 202503 .. 202608.

- **Sample** = one trading day: zip member `trades_YYYYMMDD.<version>`,
  highest version. The file for Fecha D holds the trades executed from
  about 22:20 on D-1 to about 22:00 on D (local time; first/last
  `Momento casación` medians over the 505 kept days). Contracts deliver on D,
  or on D+1 for trades executed from about 15:20 on D. Consecutive day files
  are disjoint: 481 consecutive kept-day pairs, no overlap, a gap of about
  20 minutes. Exceptions: 2025-04-28 (the blackout day) stops at about 12:00,
  2026-08-17 stops at 18:21, and 2026-04-16 and 2026-04-22 start at 22:00.
- **Values** = the `Precio` column of every row, in native file order.
  That order is approximately execution-time order (`Momento casación`): a
  median 1.9 % of adjacent rows step back in time. So each day's tape
  interleaves all open quarter-hour contracts (96..196 per day, median 192,
  same-day and next-day delivery). Measured on all 505 kept days (index field
  `contract_switch_fraction`, recomputed by `verify.sh`):
  - a median 58.6 % of consecutive rows switch contract (5-95 % range
    49.6-65.5 %, 503 days within 43.6-69.6 %);
  - exception: on 2026-04-06 and 2026-07-31 the upstream file is grouped by
    contract (one contiguous block per contract, blocks in no evident
    order; switch fraction 0.4 % and 0.2 %).

  Adjacent rows carry the same price in a median 29.5 % of pairs. Most of
  these repeats (a median 23.3 % of all pairs) are the same contract in the
  same second, i.e. several fills of one order.
- **Encoding** = the exact price in euro-cents per MWh, stored as int16
  little-endian. The source always has 2 decimals, a decimal comma and a
  `.` thousands separator (`55,20` gives 5520; `-1.975,21` gives -197521).
  Zero is written as a bare `0`.
- **Window** = trading days 2025-03-19 .. 2026-08-31, the quarter-hour-product
  era. Found empirically from the 202503 zip:
  - up to 2025-03-17: every contract is hourly (`HH:00-HH+1:00`)
  - 2025-03-18: 2,944 hourly trades for delivery on the 18th, plus 888
    quarter-hour trades for delivery on the 19th (the go-live day, not
    collected)
  - from 2025-03-19: every contract is a 15-minute product (100 % of the
    rows in every month 202503..202608)

  So hourly and QH products never mix inside the window, and the
  2018-2024 hourly era with the 2021-22 crisis prices is not collected.
  The window ends with 202608. The listing of 2026-12-20 also shows
  `trades_202609.zip`, but that zip holds only trading days 2026-09-01..21
  (fetched 2026-12-20), so September 2026 is incomplete upstream and is not
  collected.
- Realized scope: 531 era calendar days, 530 with a file (2025-04-29 has no
  file upstream: the day after the 28 April 2025 Iberian blackout), 25
  excluded (see below), so **505 samples**, 26,120,742 values,
  52,241,484 bytes. There are 14,123-117,354 trades per day (median 50,897).

## Width honesty: whole-day exclusion

int16 covers ±327.67 EUR/MWh. Rare extreme trades fall outside it, for
example -1975.21, -1999.84 and +4841.69 EUR/MWh. A trading day containing
even one such trade is **excluded whole**; values are never clipped. The
excluded dates are listed in `int16_excluded_trading_days` (manifest) and
in `filtered/<id>/build_summary.json`, with per-day counts. Realized
(build of 2026-12-20): 25 of the 530 era days with a file are excluded
(4.72 %, 1,393,888 trades):

| month | excluded / days with file |
|---|---|
| 202503 (19..31) | 0 / 13 |
| 202504 | 0 / 29 (04-29 missing upstream) |
| 202505 | 0 / 31 |
| 202506 | 4 / 30 (06-13, 06-25, 06-27, 06-30) |
| 202507 | 2 / 31 (07-16: 1 trade at 350.00; 07-22: 2 trades at 4841.69) |
| 202508 | 0 / 31 |
| 202509 | 1 / 30 (09-17) |
| 202510 | 2 / 31 (10-13, 10-30) |
| 202511 | 3 / 30 (single trades at -1195.88, -1975.21, -1249.99) |
| 202512 | 0 / 31 |
| 202601 | 2 / 31 (down to -1379.70) |
| 202602-202605 | 0 / 120 |
| 202606 | 2 / 30 (06-17 up to 341.00; 06-27 down to -1999.84) |
| 202607 | 4 / 31 |
| 202608 | 5 / 31 |

Following the screener, `build.sh` and `verify.sh` fail if more than 5 % of
the era days with a file are excluded. Above that, the int16 framing would
be selection-biased and the candidate should be abandoned rather than
shipped. The realized 4.72 % is just under that limit, and the rate is rising
in the most recent months (9 of the 62 days in 2026-07..08). Extending the
window later may cross the 5 % line.

## Source and licence

- Listing: `https://www.omie.es/es/file-access-list?...&realdir=trades`
  (100 monthly zips, 201806 .. 202609, with exact byte sizes; 202609 is
  truncated upstream and not used).
- Files: `https://www.omie.es/es/file-download?parents=trades&filename=trades_YYYYMM.zip`.
  `sources.tsv` pins each zip's size, listing epoch and sha256 (all 18
  months), enforced by download, build and verify.
- Licence: `LicenseRef-OMIE-Aviso-Legal`, https://www.omie.es/es/aviso-legal:
  > la Información de carácter público y gratuito puede ser utilizada
  > libremente, siempre que se respete íntegramente su contenido original
  > [...] En caso de que se utilice la información de la página Web de OMIE
  > en su formato original, se debe citar la fuente.

  The accepted `omie_mibel_dayahead_offer_curve_price_centi_i32` uses the
  same reading. Prices are kept unchanged, as an exact integer
  re-encoding. Citation: *Fuente: OMIE (OMI-Polo Español, S.A.), Mercado
  Intradiario Continuo, trades monthly files 202503 .. 202608,
  www.omie.es.* This is not a standard open licence.

## Format facts found while probing (2026-12-20)

- Member layout: a title row
  `OMIE - Mercado de electricidad;Fecha Emisión :DD/MM/YYYY - HH:MM;;DD/MM/YYYY;Transacciones realizadas en XBID;;;;`,
  then a blank line, then the header
  `Fecha;Contrato;Agente compra;Unidad compra;Zona compra;Agente venta;Unidad venta;Zona venta;Precio;Cantidad;Momento casación;`,
  then the trade rows, then a final `;;;;;;;;;;;` row. The text is latin-1
  with CRLF line ends.
- `Fecha` is the trading day. `Contrato` is the delivery interval
  `YYYYMMDD HH:MM-YYYYMMDD HH:MM`. On the spring DST day the contract
  `01:45-03:00` is a 15-minute product, and the quarter-hour test (end
  minute = start + 15 mod 60) accepts it. On the autumn DST day
  (2025-10-26, traded on 10-25 and 10-26) the repeated hour is labelled
  `02:00A`..`02:45A`, then `02:00B`..`02:45B` (e.g. `01:45-02:00A`,
  `02:45A-02:00B`, `02:45B-03:00`: 2,302 trades). The suffix is accepted,
  and the same quarter-hour test applies.
- `Zona compra/venta` is `10YES-REE------0`, `10YPT-REN------W`, or empty
  (the counterparty is outside MIBEL, a cross-border match). All rows are
  kept: one market and one price lattice.
- Price string shapes in 9.4 M probed rows: `99,99`, `999,99`, `9,99`,
  `-9,99`, `-99,99`, bare `0` (2.3 %), `-999,99`, and 19 rows with a
  thousands separator (`-9.999,99` / `9.999,99`).
- Every month 202503..202608 has one version (`.1`) per day. The highest version
  would be used if several existed (`multi_version_days` in the summary).
- The server ignores HTTP Range and sends no Content-Length on HEAD.
  `download.sh` therefore fetches each zip whole into a fresh `.part`,
  checks the exact pinned size, then runs `omie_mic.py validate`.

## Homogeneity and novelty

- One market mechanism (SIDC continuous matching), one unit (EUR/MWh),
  one 0.01 lattice, and one product granularity (15-minute) over the whole
  window.
- The only other OMIE family, `omie_mibel_dayahead_offer_curve_price_centi_i32`,
  is a different publication and process: the day-ahead auction bid
  ladders (`curva_pbc_uof`), at 32 bits. This recipe holds executed
  continuous-market trades.
- Only `Precio` is emitted. `Cantidad` is hollow at 16 bits (99.9 % of the
  deci-MW values are below 256, per the scout), and agent, unit and zone
  codes are identifiers.

## Scripts

- `download.sh`: checks the legal-notice clauses, checks the listing sizes
  against `sources.tsv`, fetches the 18 zips whole (286,626,904 bytes) with
  retries and a stall-based abort, and validates each payload
  semantically. It writes `SHA256SUMS` and `validation.jsonl`, which
  includes the out-of-int16 days found in each month.
- `build.sh` (`scripts/omie_mic.py build`): writes
  `samples/<id>/trade_price_centi_i16/YYYYMMDD.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/build_summary.json`.
  - Each index row adds per-day min/max, distinct count, top value and its
    fraction, negative and zero fractions, contract count,
    `contract_switch_fraction` (adjacent rows whose `Contrato` differs,
    divided by n-1; index metadata only), same-day and next-day delivery
    counts, source member and sha256.
  - The summary holds the excluded days, missing days and global
    statistics.
- `verify.sh` (`scripts/verify_mic.py`): an independent re-derivation
  (csv.reader, its own digit arithmetic). It byte-compares every sample
  and checks the index (including `contract_switch_fraction`), the manifest
  totals, the excluded-day list, the 5 % ceiling and degeneracy. It also
  fails if the median switch fraction leaves 0.4-0.8, or if more than 5
  days are contract-grouped (switch fraction < 5 %).
