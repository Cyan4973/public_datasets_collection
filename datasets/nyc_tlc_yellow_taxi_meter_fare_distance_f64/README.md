# nyc_tlc_yellow_taxi_meter_fare_distance_f64

Per-trip **metered fare** (`fare_amount`, USD) and **meter trip distance**
(`trip_distance`, miles) of every NYC yellow taxi trip in the 18 TLC monthly
trip-record files `yellow_tripdata_2023-07` .. `yellow_tripdata_2024-12`
(59,986,326 trips), emitted as native little-endian float64. These are the
stored Parquet DOUBLE bits, copied verbatim.

| series | quantity | samples | values | bytes |
|---|---|---|---|---|
| `fare_amount_usd_f64` | taximeter time-and-distance fare, USD | 18 (one per month) | 59,986,326 (if no nulls) | 479,890,608 |
| `trip_distance_mi_f64` | taximeter-reported trip distance, miles | 18 (one per month) | 59,986,326 (if no nulls) | 479,890,608 |

Each sample is one TLC monthly file's whole column, in file row order. That
file is TLC's own publication unit, about 2.8-3.8M trips (23-31 MB) per sample.

## Source

- TLC Trip Record Data: <https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page>
  (this page needs a browser User-Agent). The files are served from
  `https://d37ci6vzurychx.cloudfront.net/trip-data/yellow_tripdata_YYYY-MM.parquet`.
- The files are Parquet written by parquet-cpp-arrow 11.0.0-16.1.0, ZSTD
  (codec 6), with 1-4 row groups per file. `fare_amount` and `trip_distance`
  are OPTIONAL DOUBLE, stored as a PLAIN dictionary page plus RLE_DICTIONARY
  data pages.
- `resources.tsv` pins each month: size, S3 ETag, footer length and SHA-256,
  rows, row groups, and the summed compressed bytes of the two column chunks.
  `discover.sh` re-derives these pins from a 256 KiB tail range per file.

## License

There is no CC license. The basis is the **NYC Open Data Law**: Local Law 11
of 2012, NYC Admin. Code §23-502(d), which says *"Such public data sets shall
be made available without any registration requirement, license requirement
or restrictions on their use"*. The same yellow trip records are published on
the NYC Open Data portal as
`4b4i-vvec` "2023 Yellow Taxi Trip Data" and `rwwi-khbc` "2024 Yellow Taxi
Trip Data", both attributed to "Taxi and Limousine Commission (TLC)". The
accepted `nyc_311_descriptor_u16` recipe relies on the same basis.
`download.sh` re-fetches the law page and both portal metadata records on
every run and checks the quoted sentence, the dataset names and the
attribution.

Caveat: the AWS Open Data Registry entry `nyc-tlc-trip-records-pds` sets its
License field to the general NYC.gov Terms of Use, whose IP clause reserves
rights in website content. The TLC page itself carries only accuracy
disclaimers.

## Scope and homogeneity

- One fare regime only: every month falls under the TLC schedule in force
  since 2022-12-19 ($3.00 initial charge, $0.70 per 1/5 mile or per 60 s in
  slow traffic, $70 JFK flat fare).
  - Excluded: 2022 and earlier, which use the old $2.50/$0.50 lattice.
  - Excluded: 2025 onwards, the Congestion Relief Zone (CBD) fee era.
- 2023-01..06 are left out only because of the 1 GB primary cap. Both series
  over all of 2023-2024 would be 79.5M trips, or 1.27 GB. Starting at 2023-07
  is the earliest start that keeps both series under the cap (959,781,216
  bytes).
- Each series holds one unit from one generation process (the TPEP
  taximeter). Columns that are derived or sibling quantities are not fetched:
  tip, tolls, surcharges, total_amount, timestamps and location IDs. Green,
  FHV and HVFHV files are excluded because their fares are set by different
  processes.
- No filtering at all. Zeros, -0.0, negative fares (voids, refunds,
  disputes) and absurd outliers stay as published. Examples of such outliers
  are fares above $3,000 and odometer distances of about 400,000 miles.

## Pipeline

1. `download.sh` (~150.3 MB of HTTP ranges; the 18 source files total
   1.01 GB and are never fetched whole):
   - Runs the synthetic self-test.
   - Fetches and checks the license evidence.
   - For each month, fetches the footer range and checks it against the
     pinned SHA-256.
   - Fetches each row group's `fare_amount` and `trip_distance` column chunk
     at the offsets given in the footer.
   - Checks every range response against the pinned ETag and Content-Range
     total, so a republished file fails loudly.
   - Fully decodes and validates each month (`tlc.py check-month`) before
     marking it complete.
2. `build.sh` decodes the chunks with `scripts/tlcpq.py` and writes
   `samples/<id>/<series>/yellow_tripdata_YYYY-MM.f64` and
   `index/<id>/samples.jsonl`. `tlcpq.py` is a copy of the accepted pure-stdlib
   reader `hf_wmu_ouster_os1_64_range_mm_u32/scripts/owpq.py`. It handles:
   - the Thrift compact footer
   - ZSTD via `compression.zstd`, with a fallback to the zstd CLI
   - dictionary pages, then RLE_DICTIONARY or PLAIN fallback data pages
   - v1 and v2 pages
   - 1-bit definition levels

   Nulls are skipped and counted in the index (`null_count`).
3. `verify.sh` re-decodes every sample and requires byte equality. It then
   checks:
   - the index fields, SHA-256, and min/max/distinct/top-value computed from
     the stored doubles
   - the footer null_count and min/max statistics, where present (2024-08
     onwards)
   - at least 99.9% of values on the 0.01 lattice
   - non-degeneracy: at least 200 distinct values, and no value above 50% of
     a sample
   - nulls at most 0.1% of rows
   - the exact sample set, the manifest totals, and the 1 GB cap

Self-test: `python3 -I scripts/selftest_tlc.py`. It runs synthetic flat
OPTIONAL DOUBLE chunks through every codec, page version, dictionary
fallback, null and CRC combination, then runs synthetic monthly files end to
end, including rejection cases. The ERROR lines it prints come from those
deliberate rejections.

## Notes / risks

- Width honesty: the values are cents and hundredths of a mile, but TLC
  publishes them natively as DOUBLE. Only about 13-14% of stored values are
  exactly representable in float32 (probe of 2024-12, row group 3).
- If TLC republishes a file (the TLC page warns of future schema
  standardization), the download fails on the ETag or footer pin. Re-pin with
  `discover.sh` after checking the new schema.
- Downstream already uses the same publisher for 16-bit taxi zone IDs
  (`taxi_pu` / `taxi_do`). That is a different quantity and width. Neither
  the local nor the downstream corpus has taximeter money or distance values.
