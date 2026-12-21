# Elexon BMRS BOD CCGT bid-offer price int32 development

## Outcome

Accepted `elexon_bmrs_bod_ccgt_offer_price_pence_i32`. It holds two primary int32 series of Balancing Mechanism bid-offer prices submitted by GB combined-cycle gas turbine (CCGT) BM Units, from Elexon BMRS dataset `BOD`:
- `offer_price_pence_i32`
- `bid_price_pence_i32`

Each sample is one BM Unit, one UTC calendar year (2017-2025) and one price stream. It holds the price of every bid-offer pair record in `(timeFrom, pairId)` order, as exact signed integer pence per MWh.

This family differs from the accepted `elexon_bmrs_pn_ccgt_physical_notification_level_mw_i16`, which covers the same units but stores a different quantity (declared MW schedule levels) at a different width. The closest existing material is `omie_mibel_dayahead_offer_curve_price_centi_i32`, which holds OMIE day-ahead auction ladders. Strict v2 puts it far away: fdist 1.24 for offer and 0.82 for bid, d_bf 3.39, c_top3 1.16 / 1.35. Novelty is labelled `new_content_same_modality`: electricity-market offer-price ladders, here from a new source and market.

## Source and rights

- **API:** `https://data.elexon.co.uk/bmrs/api/v1/datasets/BOD/stream?from=Y-01-01T00:00Z&to=Y+1-01-01T00:00Z&bmUnit=<unit>`. Anonymous HTTPS, gzip-encoded JSON.
- **Requests:** 549, one per unit-year for 61 pinned CCGT BM Units × 9 years. All 549 validated and 9 returned no records.
- **Stream bytes:** 518,074,865 B gzip. The whole download directory, including the licence page, the BM Unit reference list and SHA256SUMS, is 520,520,295 B.
- **Units:** `sources.tsv` is copied unchanged from the accepted PN recipe. The 2026-12-20 reference list (3,182 BM Units) shows no drift.
- **Licence:** Elexon licence to use BMRS data. The grant reads: "Elexon Limited hereby grants You a worldwide, royalty-free, perpetual, non-exclusive licence to Use the BMRS Data", where BMRS Data means data made available on the Insights Solution website. It allows copying, publishing, adapting and commercial use with the attribution "Contains BMRS data © Elexon Limited copyright and database right [year]". `download.sh` re-checks that the attribution text is still on the page.

## Shape and conversion

- **Records:** each BOD record is one settlement-period pair. `pairId` runs -n..-1 for output decreases and 1..n for increases, and each pair carries an `offer` and a `bid` in GBP/MWh with 2 decimals.
- **Year window:** the build keeps records whose `timeFrom` lies in [Y, Y+1). The API window includes both ends, so the record at the year boundary would otherwise appear in two files.
- **Ordering:** exact duplicates are dropped (0 found) and the records are sorted by `(timeFrom, pairId)`.
- **Storage:** each price is stored as `round(x*100)` in `<i` after an exact 0.01-lattice check; 0 prices were off-lattice. verify re-derives the pence with `Decimal(repr(x))*100`.
- **Ladder structure:** ladder length per period varies from 2 to 8 pairs. In the median unit-year only 79.5% of periods have the dominant length, and the length changes a median of 217 times per year. The stream therefore has no fixed stride.
- **Interleave flags:** the advisory lag-2 and lag-4 flags come from ladders resubmitted unchanged from period to period. Every element is the same quantity.
- **Gaps:** gaps are not filled. Gap runs and the run-length-encoded number of pairs per period go to the auxiliary `filtered/<id>/period_layout.jsonl`.
- **Unit-year rules:** time coverage ≥ 0.90 (4 unit-years excluded) and 0 conflicting `(timeFrom, pairId)` keys.
- **Per-series rules:** at least 10 distinct prices and a mode share ≤ 0.80. These drop 52 + 20 offer unit-years and 62 + 13 bid unit-years.
- **Boundary prices:** ±999900 and ±9999900 pence (±9999 and ±99999 GBP/MWh, within the BSC price limits) are genuine submitted prices and are kept. The index boundary counters count only ±999900.

## Accepted output

| series | samples | units | values | bytes |
|---|---|---|---|---|
| offer_price_pence_i32 | 483 | 58 | 26,681,158 | 106,724,632 |
| bid_price_pence_i32 | 473 | 57 | 26,130,403 | 104,521,612 |
| total | 956 | | 52,811,561 | 211,246,244 |

- **Sample size:** 34,560 to 140,544 values per sample, median 53,318 overall (offer 53,284, bid 53,352). Each series has 50-57 samples per year from 2017 to 2025.
- **Mode share:** at most 0.725 for offer and 0.795 for bid. The minimum number of distinct values is 10.
- **Width:** 5.57% of offer and 5.78% of bid values lie outside int16, so int32 is the honest width (OMIE has 7.12%).
- **Strict v2: STRONG.**
  - offer: best_bf 637, top op `divide_by_gcd`, gap -6.33%, nearest fdist 0.435 (CMS GenPart_statusFlags).
  - bid: best_bf 641, gap -1.03%, nearest fdist 0.564.
  - No redundant series, no sibling clones and no fill warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I ran it myself (4m22s): 0 errors, with every sample byte-compared against an independent re-derivation.
- **build.sh:** reads only `.data/downloads`.
- **Values:** I decoded all 956 samples with struct.
  - Medians of non-boundary prices by year track the market: offer 5000 pence in 2017, 22000 in 2022 and 13300 in 2025.
  - Bid ≤ offer in 100% of the 26.1M paired records, and bid == offer in only 1.25%.
  - Bid has 10.9% negative values, 4.58% at -999900, and mode 0 in 166 samples.
  - Excerpts are real ladders, e.g. T_GRAI-6 2022 `[7000, 15200]` repeating, and T_PEMB-11 2023 `[34500×3, 65000]` with bid `[-999900, 3800×3]`.
- **Near-duplicates:** across 335 same-station, same-year sibling pairs, the lzma conditional-information share is at least 0.443 (median 0.912; random-pair baseline median 0.945). The five Pembroke units are not clones of each other.
- **Bid vs offer:** bid is not a deterministic function of offer; median H(bid|offer)/H(bid) = 0.51. Keeping bid as a second primary agrees with the Strict v2 offer-vs-bid result (fdist 1.17, c_top3 0.50).
- **Information content:** lzma reaches 57x on offer and 65x on bid, with 1.87 MB and 1.61 MB of compressed content. That is highly redundant but below several accepted 32-bit families (galvo commands, GTFS sequences, TCP sequence numbers). This is the nature of the source, which resubmits the same ladders, not padding.
- **Novelty:** `novelty.py --url` crashed on an unrelated recipe URL (an IPv6 parse error), so I matched URLs by grep. Only the PN and FUELINST Elexon recipes use the host, and none uses `datasets/BOD`. Term, type, instrument and archive queries find no other BOD or balancing-mechanism price family, locally or downstream.
- **Rights:** I read the grant and attribution text in the saved licence page. There are no credentials and no personal data.
- **Minor discrepancy (not blocking):** the builder quoted 520,617,541 download bytes. The measured totals are 518,074,865 B for the stream files and 520,520,295 B for the whole directory.
