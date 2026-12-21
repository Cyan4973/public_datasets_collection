# FCC PRS spectrum clock-auction bid price uint32 development

## Outcome

Accepted `fcc_prs_spectrum_auction_bid_price_usd_u32`. The recipe takes every submitted bid's price, in whole US dollars per license or block, from the round-by-round bid tables of every FCC forward ascending-clock spectrum auction published on the FCC Auctions Public Reporting System (PRS). It emits one native little-endian `uint32` sample per auction.

This is the first collection of spectrum-auction bid prices and the first use of the FCC PRS host. The only other FCC recipe, `fcc_mba_samknows_webget_throughput_u32`, measures broadband throughput, a different host and quantity. Existing bid/offer families (OMIE MIBEL offer curves, Elexon BOD, xatu MEV relay bids, EIP-1559 fee bids) come from different markets and generation processes. Strict v2 rates breadth OK.

## Source and rights

- Source: FCC Auctions Public Reporting System, `https://auctiondata.fcc.gov/public/projects/auction<N>/static_files/{bids,clock_bids}.zip/download` for 102, 103, 105, 107, 108, 110 and 113, and the `projects/1000/reports/forward-bids/download` CSV report for Auction 1002.
- Download: 68,283,963 bytes (seven zips, 47,803,020 B, plus the 20,480,943 B 1002 CSV). Every file's size, sha256, exact header, auction_id and data-row count are pinned in `auctions.tsv`.
- License: US Government work, public domain under 17 U.S.C. 105 (`LicenseRef-US-Government-Public-Domain`).

The PRS is the FCC's own public reporting system, and its bid files are FCC records released after each auction closed. PRS pages and file-format PDFs carry no license, terms or restriction. www.fcc.gov policy pages return 403 to the proxy. Supporting evidence: the FCC Open Data portal (opendata.fcc.gov) labels its auction-related datasets "Public Domain U.S. Government". The FCC-24-136 Measuring Broadband America open-data statement is correctly not relied on. Bidder names and FRNs (corporate registrants) are read only for validation and never emitted.

## Shape and conversion

The natural record is one complete auction bid table. The kept column is `bid_amount` (102, 103, 107, 1002) or `price` (105, 108, 110, 113), which the FCC file formats define as an Integer price in whole dollars. Each value must match `[0-9]+` and be at most 2^32-1; anything else, a ragged row, a foreign auction_id or a row-count mismatch is fatal. Nothing is clipped or coerced.

Rows are stable-sorted by (stage, round) ascending, keeping the published intra-round order. Some files are published in descending round order, and 1002 restarts round numbers in each of its four stages. All bid rows are kept: simple, switch, quantity-0 drop bids, system "missing" bids, and 1002's 129 AON/Backstop rows.

Excluded:
- 101 (simultaneous multiple-round auction, free bid amounts on increment ladders).
- 903, 904 and 1001 (reverse auctions).
- Assignment phases.
- 83, 99, 100, 109 and 112 (broadcast or FM-translator auctions without forward clock bid tables).
- The start-of-round, clock, net and results price columns.

## Accepted output

- Primary samples: 8
- Primary values: 2,124,563
- Primary bytes: 8,498,252
- Median sample: 166,572.5 values

| Auction | Values | Min | Max | Distinct | Top-value share |
|---|---|---|---|---|---|
| 102 | 109,570 | 200 | 45,225,000 | 1,329 | 4.9% |
| 103 | 187,507 | 1,000 | 43,173,000 | 1,922 | 7.5% |
| 105 | 654,028 | 1,000 | 57,280,000 | 3,181 | 3.2% |
| 107 | 134,912 | 1,000 | 609,592,000 | 4,728 | 1.2% |
| 108 | 665,637 | 500 | 17,632,000 | 687 | 6.6% |
| 110 | 197,826 | 1,000 | 287,736,000 | 3,181 | 1.5% |
| 113 | 29,445 | 1,000 | 974,199,000 | 2,012 | 0.6% |
| 1002 | 145,638 | 5,000 | 548,838,000 | 4,864 | 0.7% |

- Aggregate SHA-256 of samples concatenated in order 102, 103, 105, 107, 108, 110, 113, 1002: `93edb37f4ea6c99702a2014955efbbf7987f2b9f09e891b69b23029458f138c5`
- Strict v2: verdict OK, best_bf 11.63, top op `zl.range_pack`, gap_pct -0.47. Nearest family is `encode_total_rnaseq_star_unique_plus_signal_rpm_f32` at fdist 0.294 (d_bf 0.337, c_top3 0.748), not a clone. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py staging/fcc_prs_spectrum_auction_bid_price_usd_u32`: PASS, no warnings.
- `verify.sh` run by the judge: verify_ok. Every sample was re-derived byte-for-byte from the pinned downloads through an independent DictReader, Decimal and bucketing path. `build.sh` reads only local pinned files.
- Bytes, decoded with `struct '<I'`:
  - No zeros, maximum below 2^30.
  - 16-93% of values per sample are at least 2^16 and up to 14% are at least 2^24, so the u32 width is honest.
  - 50-99% of values are multiples of $1,000 and 93-100% are multiples of $100, matching FCC rounding.
  - Round-over-round clock increments are about 10-18%.
- Source-row semantics: across auctions, 93-97% of bids are at the round clock price, most of the rest at the start-of-round price (drop bids), and a few at intra-round price points. This confirms the column is the submitted bid price. Repeated adjacent values come from several bidders bidding the same product in a round.
- Homogeneity: same unit, generation process and rounding lattice. Per-auction medians differ by about 2 decades, but every sample spans 4-6 decades and the log-ranges overlap heavily. 101 (SMR) was excluded rather than used for padding.
- Volume: the 8 auctions are the whole forward-clock population on the PRS, each a large natural record.
- Novelty:
  - auctiondata.fcc.gov is not used by any other recipe (grep of datasets/ and staging/).
  - novelty.py term search and the --type/--instrument/--archive checks return no matches.
  - novelty.py --url crashed on an unrelated recipe's URL (Invalid IPv6 URL); that is a tool defect to fix separately.
- Rights: a PRS page probe shows no terms. The FCC Open Data catalog (Socrata API) labels FCC auction datasets "Public Domain U.S. Government". There is precedent in 86 accepted US-Government public-domain manifests.
