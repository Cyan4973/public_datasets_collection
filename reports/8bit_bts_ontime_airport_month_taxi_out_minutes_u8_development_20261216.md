# BTS On-Time Performance taxi-out minutes uint8 development

## Outcome

Accepted `bts_ontime_airport_month_taxi_out_minutes_u8`. It holds one native uint8 primary series: the BTS `TaxiOut` value for each departure, in whole minutes from gate departure (OUT) to wheels-off (OFF). There is one sample per origin airport per calendar month, in actual departure-time order, for 2023-01 through 2024-12.

This is the first local recipe from BTS TranStats. The downstream corpus already has six 16-bit families cut from the same On-Time table: scheduled arrival and departure minute, destination airport, origin and destination city-market ID, and distance group. They come from January 2024 in file order. None of them carries taxi-out time, and it cannot be derived from them because they hold scheduled times, not the actual OUT and OFF times. Novelty is therefore a new quantity from a known source, not a new source.

## Source and rights

- Source: BTS TranStats PREZIP, `https://transtats.bts.gov/PREZIP/On_Time_Reporting_Carrier_On_Time_Performance_1987_present_{YYYY}_{M}.zip`. There are 24 monthly files, 2023_1 .. 2024_12.
- Download: 694,112,854 bytes. Each file's size, Last-Modified (2023-03-28 .. 2025-03-14) and SHA-256 are pinned in `resources.tsv`, and both download.sh and verify.sh enforce them.
- Each zip contains exactly one CSV (110 quoted columns, trailing empty column, about 240 MB uncompressed) plus `readme.html`. The readme documents `TaxiOut` as "Taxi Out Time, in Minutes".
- License: US Government work, public domain. 17 U.S.C. 105(a) says: "Copyright protection under this title is not available for any work of the United States Government". The records are factual departure statistics that BTS, a US DOT statistical agency, compiles from mandated carrier filings and publishes. The same basis was accepted for `boem_ogora_completion_monthly_gas_volume_u32`. Weak point: bts.gov and transportation.gov policy pages return 403 to anonymous clients, so no agency-hosted license sentence is pinned.
- No personal data. Tail and flight numbers exist in the source but are not emitted.

## Shape and conversion

- Natural record: one origin airport and one calendar month. It holds every non-cancelled departure with a TaxiOut value, as one byte per departure.
- Ordering: `FlightDate ordinal * 1440 + minutes(CRSDepTime) + DepDelay`, with ties broken by the source data-row index. This handles departures delayed past midnight and `DepTime = 2400`. In 63 of 13.7M rows the key disagrees with DepTime modulo 1440, mostly on DST changeover days. These rows affect ordering only, never values.
- Policy:
  - Rows with `Cancelled = 1` are dropped (184,258).
  - A blank TaxiOut on a non-cancelled row never occurs (0).
  - Diverted flights that have a TaxiOut are kept.
  - A non-integer or negative TaxiOut stops the build (none occurred).
  - Values above 255 are dropped and counted. There was 1 in 24 months, at a below-floor airport, so 0 are dropped from emitted samples.
- Conversion: the decimal text `"16.00"` is parsed to an integer and stored unchanged as uint8. No remaps, helpers or auxiliary series.
- Floor: airport-months with fewer than 1,000 departures are not emitted. That excludes 5,881 small airport-months but keeps 90.7% of all kept departures.

## Accepted output

- Source rows: 13,926,960. Kept departures: 13,742,701. Emitted: 12,461,712.
- Primary samples: 2,210 (85-100 per month, all 24 months)
- Distinct origins: 102 (80 present in all 24 months)
- Primary values = bytes: 12,461,712
- Minimum sample: 1,000. Median: 3,376. Maximum: 29,697 (2024-05 ATL).
- Value range: 1..222, with 195 distinct values. The top values are 13, 12, 14, 15 and 11 minutes, each 7.0-8.0%. 0.66% of values exceed 60 min.
- Diverted departures kept in emitted samples: 30,732. over_255_dropped: 0 in every sample.
- Strict v2: OK. best_bf 1.728 (top op zl.fse). The nearest family is `gnomad_hgdp1kg_v312_format_dp_read_depth_u8` at fdist 0.231 (d_bf 3.2%, c_top3 4.6%). Transformer gap is -0.68%.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I re-ran it myself. It exited 0, re-checked sha256 for all 24 zips and re-derived all 2,210 samples byte-exactly with its own datetime ordering.
- **Raw cross-check (2023-02, my own parser):**
  - TaxiOut equals `(WheelsOff - DepTime) mod 1440` on all 493,730 non-cancelled rows.
  - 0 duplicate flight keys.
  - 0 non-integer or zero values.
  - All 85 per-airport histograms are identical to the emitted samples.
- **Bytes:**
  - Per-airport distributions look physically plausible: ATL and DEN medians are 14-15 min; LGA and ORD have heavier tails.
  - No fill, no duplicate samples, no widening.
  - Time order carries congestion structure: lag-1 autocorrelation is 0.02-0.51, against about 0 when shuffled. Ordered 2024-01 ORD xz-compresses to 12,348 bytes vs 13,036 shuffled.
- **Rights:**
  - Confirmed the 17 U.S.C. 105(a) text myself.
  - BTS and DOT policy pages returned 403 to curl and WebFetch; the data.gov API returned 404; DOT's `data.json` does not list this table.
  - Accepted on the federal-factual-records basis, citing the BOEM OGOR-A precedent.
  - Scripts contain no credentials; build.sh makes no network calls.
- **Novelty:**
  - `novelty.py` terms, type, instrument and archive queries: no prior local recipe and no registry row.
  - The `--url` pass crashed on another recipe's malformed URL. A manual grep of `datasets/`, `attempts/` and staging manifests found no transtats or bts.gov use.
  - Downstream `bts_*` 16-bit families are scheduled-time, ID and distance columns, not TaxiOut.
- **Homogeneity:** one unit, one 1-minute lattice, one carrier-reporting process, one post-COVID period. Airport-month framing follows accepted station-month precedents (ASOS one-minute, Bicing).
- **Note for later scouting:** the staging `rijdendetreinen_nl_train_departure_delay_minutes_u8` is a transport-minutes u8 neighbour. It is not in the accepted pool yet, so Strict v2 did not compare against it.
