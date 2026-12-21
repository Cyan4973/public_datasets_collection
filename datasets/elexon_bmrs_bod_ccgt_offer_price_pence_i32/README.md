# Elexon BMRS Bid-Offer Data: GB CCGT BM Units, offer (and bid) prices, int32 pence

Balancing Mechanism **Bid-Offer Data** (Elexon BMRS dataset `BOD`) of the GB
combined-cycle gas turbine (CCGT) BM Units. For every half-hour settlement
period each unit submits a ladder of bid-offer pairs (`pairId` -n..-1 for
output decreases, 1..n for increases). Each pair carries an **offer** price
(GBP/MWh the unit asks to increase output) and a **bid** price (GBP/MWh it
pays to decrease output), both on a 0.01 GBP/MWh lattice.

One sample = one BM Unit x one UTC calendar year (2017-2025) x one price
stream: the price of every pair record whose `timeFrom` lies in the year,
ordered by `(timeFrom, pairId)`, written as exact signed integer pence
(`price * 100`) in raw little-endian `int32`.

- `offer_price_pence_i32`: the primary series.
- `bid_price_pence_i32`: a second primary over the same records. In the
  build-phase Strict v2 run it was neither a sibling clone of the offer
  stream nor a fill warning (see Realized scope), so it stays primary.

Contains BMRS data © Elexon Limited copyright and database right 2017-2025.
Licence: <https://www.elexon.co.uk/bsc/data/balancing-mechanism-reporting-agent/copyright-licence-bmrs-data/>

## Source and licence

- API: `https://data.elexon.co.uk/bmrs/api/v1/datasets/BOD/stream?from=Y-01-01T00:00Z&to=Y+1-01-01T00:00Z&bmUnit=<unit>`
  (anonymous HTTPS, JSON, gzip on request). Records come unordered. The
  window filters on `timeFrom` and includes **both** ends, so the record at
  `Y+1-01-01T00:00Z` appears in two adjacent files. The build keeps
  `timeFrom` in `[Y, Y+1)`. Seeing a settlementDate `06-02` in a
  `06-01T00:00Z..06-02T00:00Z` probe comes from that inclusive bound plus the
  BST offset of settlement dates (06-01T00:00Z is period 3 of 06-01). The
  API does not filter on some other field.
- Units: `sources.tsv` is copied unchanged from the accepted
  `elexon_bmrs_pn_ccgt_physical_notification_level_mw_i16`. It lists all 61
  BM Units with `fuelType == "CCGT"` and an Elexon BM Unit id (53 `T_`, 8
  `E_`). `download.sh` re-fetches `/reference/bmunits/all` and reports drift,
  but always uses the pinned list.
- Licence: Elexon licence to use BMRS data (worldwide, royalty-free,
  perpetual; commercial use and redistribution allowed with the attribution
  above). It is the same basis as the two accepted Elexon recipes.
  `download.sh` checks that the live licence page still carries the
  attribution text.

## Scripts

- `download.sh`: runs the self-test, fetches the licence page and the BM Unit
  reference list, then makes 549 per-unit per-year BOD stream requests,
  stored gzip as `downloads/<id>/bod/<unit>/<year>.json.gz`. Each body is
  validated by `scripts/bod.py validate` before it is renamed. Stall-based
  curl limits, no `--max-time`. Files that already validate are skipped.
  There are no all-BMU queries. Expected about 0.5-0.7 GB (about 0.8-1.2 MB
  gzip per active unit-year).
- `build.sh`: runs `scripts/bod.py selftest` (synthetic records covering
  ordering, the year bounds, exact duplicates, ±9999 values, off-lattice
  values, conflicting keys and pence rounding over a dense grid), then
  `scripts/bod.py build`. Outputs:
  - `samples/<id>/{offer,bid}_price_pence_i32/<UNIT>_<YEAR>.bin`
  - `index/<id>/samples.jsonl`
  - `filtered/<id>/build_summary.json` (every unit-year, its statistics and
    its exclusion reasons)
  - `filtered/<id>/period_layout.jsonl` (gap runs and the run-length-encoded
    pairs-per-period sequence, from which period boundaries can be recovered)
- `verify.sh`: `scripts/bod.py verify` re-derives everything on its own path
  (`gzip.open`/`json.load`, `datetime.fromisoformat`,
  `Decimal(repr(x))*100`, struct `<i`). It byte-compares the samples,
  re-checks the index statistics and the per-series manifest scope, and
  rejects degenerate and byte-identical samples.

## Rules (build and verify)

| scope | rule | threshold | why |
|---|---|---|---|
| unit-year | prices on the 0.01 lattice | all | exact pence, width honesty |
| unit-year | conflicting `(timeFrom, pairId)` keys after exact dedupe | 0 | ambiguous resubmissions |
| unit-year | time coverage (union of record intervals / year) | >= 0.90 | partial years (commissioning, closure) |
| per series | distinct prices | >= 10 | flat mothballed or placeholder-only years |
| per series | mode share (most frequent price) | <= 0.80 | near-constant samples (gate fill warning) |

## Data notes (probes, 2026-12-20)

| unit-year | records | offer distinct / mode share | bid distinct / mode share |
|---|---|---|---|
| T_PEMB-11 2023 | 59,486 | 43 / 0.19 | 314 / 0.27 |
| T_GRAI-6 2020 | 44,337 | 530 / 0.14 | 938 / 0.36 |
| T_KEAD-1 2017 | 44,726 | 134 / 0.25 | 144 / 0.22 |
| T_SHBA-1 2021 | 53,968 | 315 / 0.24 | 246 / 0.46 |
| T_DIDCB6 2025 | 52,321 | 34 / 0.23 | 121 / 0.43 (-999900 is 29%) |
| E_BRGG-1 2019 | 48,002 | 19 / 0.30 | 6 (bid dropped) |
| E_FAWN-1 2023 | 70,068 | 1, all 500000 (dropped) | 3 (dropped) |

- Over the ~373k probe records: no exact duplicates, no conflicting keys,
  no off-lattice prices. Every record is one 1800 s period starting on :00
  or :30. `offer` and `bid` are JSON floats and `pairId` is an int.
- ±9999 GBP/MWh (±999900 pence) are conventional "will not trade" prices.
  Units submit them for pairs they will not trade, and they are kept as real
  values. A few units (T_PEMB-31/41, T_SVRP-10/20, T_SUTB-1, E_PETEM1,
  T_KILLPG-1 3,000,000) also submit up to ±99999 GBP/MWh (±9,999,900 pence).
  These are also kept but are not counted in the boundary counters. Per sample
  they are counted as `boundary_pos_count` and `boundary_neg_count`. Bids at
  -9999 are common (11% of T_PEMB-11 2023 bids, 41% of E_BRGG-1 2019 bids).
- Nearest existing type: `omie_mibel_dayahead_offer_curve_price_centi_i32`
  (OMIE hourly auction price ladders, sorted within each hour). BOD is a
  per-unit time series of resubmitted ladders with long exact repeats across
  periods. The gate report must compare the two.

## Homogeneity

The family covers one quantity per series (BM offer price, BM bid price), one
unit (pence/MWh on the 0.01 GBP lattice), one technology class (CCGT gas
units) and one generation process (BM BOD submissions). Records are ordered
period by period and, within a period, along the pair ladder; this is the
natural submission record, the same layout as the OMIE ladders. Wind,
batteries, pumped storage, OCGT, nuclear and interconnector BM Units are not
requested.

## Realized scope (build 2026-12-20)

Download: 520,617,541 bytes, 549 unit-year responses. Unit-years: 9 had no
records (unit not yet or no longer registered) and 4 failed coverage < 0.90.
None had duplicates, conflicts or off-lattice prices.

| series | samples | units | values | bytes | series exclusions |
|---|---|---|---|---|---|
| offer_price_pence_i32 | 483 | 58 | 26,681,158 | 106,724,632 | distinct<10: 52, mode_share>0.8: 20 |
| bid_price_pence_i32 | 473 | 57 | 26,130,403 | 104,521,612 | distinct<10: 62, mode_share>0.8: 13 |

Each year has 50-57 samples per series. Samples hold 34,560-140,544 values
(median about 53.3k). Across offer samples, the deciles of the
most-frequent-value share are 0.07-0.41 (max 0.72), and of the distinct
values 47-526 (min 10, max 980). Across bid samples, the mode-share deciles
are 0.15-0.49 (max 0.795) and the distinct-value deciles 50-841 (max 1,614).
Bid values at -999900 are 4.6% of all bid values.

Ladder length (pairs per period, over the kept offer unit-years): 2: 27%,
3: 44%, 4: 19%, 5: 7%, 6-8: 3%. 442 of 483 unit-years change ladder length
during the year, so the record stream has no fixed stride.

Strict v2 (`tools/autocollect/zlsim.py gate`, 2026-12-20): verdict STRONG.
No redundant series, no sibling clones, no fill warnings.
- offer: best_bf 637, top op `divide_by_gcd`, gap -6.3%; nearest neighbour
  fdist 0.435 (a CMS GenPart_statusFlags family).
- bid: best_bf 641, gap -1.0%; nearest neighbour fdist 0.565.
- offer vs bid: fdist 1.17, c_top3 0.50 (only d_bf 0.007 is close), so not
  clones.
- vs `omie_mibel_dayahead_offer_curve_price_centi_i32` (offer_price_centi_i32,
  best_bf 21.6): fdist 1.24 for offer and 0.82 for bid, d_bf 3.39, c_top3
  1.16 / 1.35. Far apart.
- Advisory interleave screen: median |x[i]-x[i-L]| = 0 at lag 2 (offer) and
  lag 4 (bid). This comes from the ladder being resubmitted unchanged from
  period to period. It is not a fixed-tuple interleave: ladder length varies
  (2-8 pairs) and every element is the same quantity (the price of one MW
  band). The data are run-heavy and highly compressible, which is the nature
  of BM submissions.
