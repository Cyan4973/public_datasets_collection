# BTS DB1B Market fare (integer cents) uint32 development

## Outcome

Accepted `bts_db1b_market_fare_cents_u32` from the US DOT Bureau of
Transportation Statistics (BTS) TranStats PREZIP bulk files of the Airline
Origin and Destination Survey (DB1B), Market table.

The emitted quantity is **MktFare**. It is the fare given to one directional
market of a sampled airline itinerary. BTS computes it as
`ItinYield * MktMilesFlown`, which prorates the itinerary fare by distance. It
is stored exactly as integer US cents.

This is the first airline-fare family in the corpus. The two other BTS recipes
(`bts_t100_segment_monthly_payload_lb_u32` and
`bts_ontime_airport_month_taxi_out_minutes_u8`) use different files and
quantities.

The judge's first review asked for a text-only repair: the README and manifest
had wrongly said the two eras differ in row ordering. The second review accepts
the recipe. The output is byte-identical between the two reviews.

## Source and rights

- Source: `https://transtats.bts.gov/PREZIP/Origin_and_Destination_Survey_DB1BMarket_<YYYY>_1.zip`
  for every year 2000-2025.
  - 26 zips, 2,011,182,168 bytes in total.
  - Per file, `resources.tsv` pins the Content-Length, the CSV-member CRC-32
    and the compressed and uncompressed sizes. `download.sh` writes a sha256
    ledger.
  - 2000 is the earliest year served (1993-1998 return 404).
- Each zip holds one deflate CSV member, which inflates to 0.79-1.87 GB and is
  never written to disk, plus `readme.html`. The readme defines
  `MktFare = ItinYield*MktMilesFlown` and is identical in 2000 and 2025.
- License: public domain, as a US Government work (17 U.S.C. 105(a):
  "Copyright protection under this title is not available for any work of the
  United States Government"). BTS is a federal statistical agency of US DOT.
  The licence basis and portal are the same as for the accepted BTS recipes.
- Safety: rows carry itinerary and market IDs, airports, carriers, passenger
  counts and fares, with no passenger identity. Only MktFare is emitted.

## Shape and conversion

- Natural record: one published quarterly DB1B Market file. Only Q1 is taken,
  so seasons are not mixed and the output stays under the 1 GB cap.
- Conversion: the decimal string has exactly 2 fraction digits
  (`noncanonical_fare_strings = 0`). It is converted with integer arithmetic to
  `cents = dollars*100` and stored as little-endian uint32 in published row
  order (ItinID, then MktID). There is no sorting.
- Missing values: there are no blanks. 12 negative fares (2003: 9, 2004: 2,
  2009: 1) cannot be stored in uint32, so they are dropped and counted per
  sample. Zero fares are real award or zero-fare tickets and are kept.
- Regime split: there are two primary series, by BTS proration arithmetic.

| series | years | itinerary whole-dollar-sum fraction | whole-dollar share | half-dollar share |
|---|---|---|---|---|
| `mkt_fare_cents_2000_2011` | 2000-2011 | 0.110-0.160 | 0.060-0.108 | 0.099-0.151 |
| `mkt_fare_cents_2012_2025` | 2012-2025 | 0.997-0.998 | 0.42-0.54 | 0.72-0.81 |

Row ordering is the same in both eras: ItinIDs are fare-ascending within route
groups. The nondecreasing adjacent-pair fraction is 0.78-0.81 for 2000-2011 and
0.82-0.87 for 2012-2025. `verify.py` enforces the split with the itinerary-sum
fraction (< 0.5 and > 0.95).

## Accepted output

- Samples: 26 (12 + 14)
- Primary values: 136,887,225 (54,988,189 + 81,899,036)
- Primary bytes: 547,548,900 (219,952,756 + 327,596,144)
- Smallest sample: 3,139,631 values (2021Q1)
- Median sample: 5,283,168.5 values
- Largest sample: 7,409,931 values (2024Q1)
- Value range: 0 to 168,600,000 cents. The maximum is a 2014 source outlier,
  kept as published. Per-sample medians are $156.50-234.00, and 1.4-4.6% of
  values exceed 65,535 cents.
- Lag-1 equal fraction: 0.27-0.32, from the paired markets of round trips.
- Strict v2: STRONG.
  - `mkt_fare_cents_2000_2011`: best_bf 2.866, nearest fdist 0.336.
  - `mkt_fare_cents_2012_2025`: best_bf 3.538, nearest fdist 0.492.
  - The nearest neighbour of both is `snap_roadnet_*_node_i32`; neither is a
    clone.
  - No redundant series, no sibling clones, no fill warnings and no interleave
    warnings.

## Judge checks

- `gate.py staging/bts_db1b_market_fare_cents_u32`: PASS, no warnings.
- `bash verify.sh`, run by me: exit 0, `verify: OK`. All 26 samples were
  re-derived byte for byte with the independent raw-zlib and `rsplit` parser,
  and the index and manifest totals match.
- I decoded the first 20,000 CSV rows of 2005Q1 and 2023Q1 with `csv.reader`.
  The MktFare cents equal the first 20,000 stored uint32 values exactly.
- I inspected the distributions of 2000, 2007, 2014, 2021 and 2025 with
  `array`: percentiles, distinct counts (95k-118k), top values (at most 5.2%,
  zeros in 2000), share above 65535, and nondecreasing pairs. The values are
  genuine cent-lattice fares and uint32 is the honest width.
- I probed the Passengers > 1 share in 50k-row prefixes of 13 years. It is
  11-27% in every era, so there is no hidden regime change inside a series.
  The README remark that grouping happens "in recent files" is imprecise, but
  it is descriptive only.
- I fetched the 17 U.S.C. 105 text myself and read the bundled `readme.html`,
  which sets no use terms. I grepped the scripts for credentials and found
  none.
- `novelty.py --terms DB1B MktFare airfare ...` matched only this recipe. The
  `--type` and `--instrument` searches returned 0. The bts_transtats archive
  holds only T-100 and on-time.
- Repair from cycle 1: I grepped the README and manifest, and no statement
  still contrasts row ordering between the eras. A code comment in
  `scripts/build.py` still reads "rows ordered by fare within a route". It is
  true of both eras and does not affect the output.
