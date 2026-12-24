# bts_db1b_market_fare_cents_u32

Airline market fares from the US DOT **Airline Origin and Destination Survey
(DB1B)**, Market table: the BTS 10% sample of reporting-carrier domestic
itinerary tickets. The emitted quantity is **MktFare**, the fare attributed to
one directional market (an origin to destination trip, possibly several
coupons) of a sampled itinerary. BTS computes it as `ItinYield * MktMilesFlown`,
i.e. it prorates the itinerary fare by distance. It is published in US dollars
with exactly 2 decimals and stored here exactly as **integer cents in uint32**.

- Source: BTS TranStats PREZIP,
  `https://transtats.bts.gov/PREZIP/Origin_and_Destination_Survey_DB1BMarket_<YYYY>_1.zip`
- Scope: the first-quarter file of every year **2000-2025** (26 files, 26
  samples). 2000 is the earliest year the PREZIP directory serves (1993-1998
  return 404).
- Licence: US Government work, public domain (17 U.S.C. 105). Same portal and
  licence basis as the accepted `bts_t100_segment_monthly_payload_lb_u32` and
  `bts_ontime_airport_month_taxi_out_minutes_u8`.

## Output

| series | kind | samples | values | bytes | content |
|---|---|---|---|---|---|
| `mkt_fare_cents_2000_2011` (primary) | uint32 LE | 12 (`<YYYY>Q1.bin`) | 54,988,189 | 219,952,756 | MktFare cents, rounded-yield regime |
| `mkt_fare_cents_2012_2025` (primary) | uint32 LE | 14 (`<YYYY>Q1.bin`) | 81,899,036 | 327,596,144 | MktFare cents, exact-split regime |

Total: 26 samples, 136,887,225 values, 547,548,900 bytes. Samples range from
3.1M values (2021, the COVID quarter) to 7.4M (2024).

The index rows (`index/<id>/samples.jsonl`) also record `year`, `sha256`,
stored-uint32 `min`/`max`, `zero_count`, `lag1_equal_fraction`,
`whole_dollar_fraction`, `half_dollar_lattice_fraction`,
`noncanonical_fare_strings`, `negative_fare_rows_dropped`, `itinerary_count`
and `itinerary_sum_whole_dollar_fraction` (the share of itineraries whose
market fares add up to a whole-dollar amount).

## Pipeline

1. `download.sh` fetches the 26 zips (2,011,182,168 bytes in total) with
   resumable curl (`-C -`, `--speed-limit/--speed-time`, no `--max-time`).
   Before fetching, it checks the HEAD Content-Length against the pin in
   `resources.tsv`. Each file is accepted only after
   `scripts/validate_zip.py` passes:
   - the member set is exactly CSV + `readme.html`;
   - the local and central header CRC-32 and sizes match the pins;
   - the whole CSV member inflates in memory with a matching CRC-32;
   - the exact 42-column header is present;
   - the first 2,000 rows have Year/Quarter = `<YYYY>`/1 and a valid MktFare;
   - the file has at least 1M data lines.

   The CSV is **never extracted to disk**: each zip inflates to 0.8-1.9 GB.
2. `build.sh` streams each CSV member through `zipfile` + `csv.reader`, finds
   `MktFare`, `Year` and `Quarter` by header name, converts every MktFare
   exactly to cents and writes one uint32 file per zip into the series of its
   regime (years < 2012 or >= 2012). The conversion uses integer arithmetic
   on the decimal string, never a float.
3. `verify.sh` re-derives each sample independently and compares the bytes:
   - it parses the local header itself, inflates with raw
     `zlib.decompressobj(-15)` and checks the CRC-32;
   - it splits lines as bytes and takes MktFare with `rsplit` from the right
     (the 7 trailing columns are unquoted numerics);
   - it checks the index fields, the exact file set and the per-series
     manifest totals;
   - it checks the regime: the itinerary whole-dollar-sum fraction must be
     < 0.5 for every 2000-2011 sample and > 0.95 for every 2012-2025 sample;
   - it rejects degenerate samples: < 1,000 values or < 1,000 distinct
     values, one value at >= 50%, max <= 65535, or zero fraction >= 25%.

## Policies

- Every data row is kept, except 12 rows (out of 136.9M) whose MktFare is
  negative (`-29.03`, `-2.50`, ...: 2003: 9, 2004: 2, 2009: 1). uint32 cannot
  hold them, so they are dropped and counted per sample
  (`negative_fare_rows_dropped`); verify re-derives the same count, and more
  than 1e-4 of a file being negative is fatal. A blank, non-numeric,
  more-than-2-decimal or >= 2^32-cent MktFare is fatal, as is a wrong field
  count or Year/Quarter. Zero fares are real values (zero-fare / award
  tickets) and are kept.
- Published row order is kept (no sorting). Rows come ItinID by ItinID, then
  MktID, so the two markets of a round trip are adjacent and often carry
  equal prorated fares. In recent files, rows of identical itineraries are
  grouped, with `Passengers` > 1.
- Only the Market table is used. The whole-dollar Ticket `ItinFare` is never
  mixed in. Only Q1 is taken, so seasons are not mixed and the output stays
  under 1 GB.

## Regimes (why two series)

All 26 files share the byte-identical header and the identical bundled
`readme.html` definition: same field, unit (USD, 0.01 lattice) and sampling.
The full build nevertheless shows a sharp step between 2011 and 2012 in how
BTS computes the distance proration:

| years | itinerary whole-dollar-sum fraction | whole-dollar share | half-dollar lattice share |
|---|---|---|---|
| 2000-2011 | 0.110-0.160 | 0.060-0.108 | 0.099-0.151 |
| 2012-2025 | 0.997-0.998 | 0.42-0.54 | 0.72-0.81 |

- **2000-2011 (rounded yield):** the market fares of an itinerary add up to a
  whole-dollar amount for only 11-16% of itineraries. MktFare looks like a
  rounded `ItinYield` times miles, so the cents are arbitrary. Fare-ascending
  runs within a route (e.g. `157.93, 157.93, 163.09, 163.09, 168.06, ...`)
  come from the row ordering shared by both eras, described below.
- **2012-2025 (exact split):** the market fares add up exactly to the
  whole-dollar itinerary fare for ~99.8% of itineraries, so round trips give
  whole or half dollars and one-way splits give complementary cents
  (`130.01` + `181.99`). Rows follow ItinID/MktID order, with ItinIDs
  fare-ascending within route groups, as before 2012 (e.g. 2014 starts
  EWR-ORD/ORD-EWR `266.50, 266.50, 266.50, 268.00, 268.00, 268.50, ...`).

**Row ordering is the same in both eras:** rows come in ItinID/MktID order,
and BTS assigns ItinIDs in ascending fare order within route groups. If
anything, 2012-2025 is the more fare-ordered era. The nondecreasing
adjacent-pair fraction of stored values is 0.782-0.810 for 2000-2011 and
0.820-0.874 for 2012-2025. Both eras also have the same lag-1 equality
(0.27-0.32, from the paired markets of round trips).

The two eras are emitted as two primary series, one per regime, rather than
mixed, only because the proration arithmetic and value lattice differ: the
itinerary whole-dollar-sum fraction and the whole/half-dollar shares in the
table above. They are not clones, because their value distributions differ.
Each regime is internally consistent from year to year, and verify enforces
the split with the itinerary-sum fraction.

Other properties seen in the data: zero fares are 5.2% of 2000 rows, falling
to 0.1% by 2022-2025. Some extreme maxima (up to 168,600,000 cents in 2014)
are source values kept as published.

## Novelty

There is no DB1B, airline-fare or MktFare family in `datasets/`,
`attempts/dataset_status.tsv`, the pipeline ledger or the downstream lists
(`novelty.py --terms DB1B MktFare airfare`). The other BTS recipes use
different files and quantities (T-100 payload pounds, on-time taxi-out
minutes).

## Probe evidence (2026-12-23)

- HEAD of all 26 URLs gave 200, with Content-Length and Last-Modified as
  recorded in `resources.tsv`. A one-byte range GET returns 206.
- 128 KiB prefixes of 2000/2003/2008/2011/2015/2021/2025 inflate to the same
  header. MktFare is at index 34, every prefix value has exactly 2 decimals,
  and the maximum prefix value is 3549.00.
