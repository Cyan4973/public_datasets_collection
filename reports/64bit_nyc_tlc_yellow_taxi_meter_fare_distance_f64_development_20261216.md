# NYC TLC yellow taxi meter fare and distance float64 development

## Outcome

Accepted `nyc_tlc_yellow_taxi_meter_fare_distance_f64`. It holds two homogeneous native float64 series from the NYC TLC yellow-taxi trip records:
- `fare_amount_usd_f64`: the time-and-distance fare computed by the meter, USD.
- `trip_distance_mi_f64`: the trip distance reported by the taximeter, miles.

Each sample is one TLC monthly trip-record file's whole column, in file row order. The months are 2023-07 to 2024-12, all under the fare schedule in force since 2022-12-19.

This is the first local TLC recipe. Downstream already ingests the same publisher's yellow files, but only as 16-bit pickup and dropoff zone IDs (`taxi_pu` / `taxi_do`, 2024-01..06). Those are categorical identifiers, not metered money or distance, so this recipe is a new quantity, not a new source.

## Source and rights

- Source: NYC TLC Trip Record Data, `https://d37ci6vzurychx.cloudfront.net/trip-data/yellow_tripdata_YYYY-MM.parquet`, linked from `https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page`.
- Pins: 18 monthly files in `resources.tsv`, each pinned by:
  - object size and S3 ETag
  - footer length and SHA-256
  - rows and row groups
  - per-column chunk byte totals
- Source files total 1,009,319,396 bytes. Only 150,307,918 bytes of HTTP ranges are fetched: the footers plus the `fare_amount` and `trip_distance` column chunks.
- Licence: NYC Open Data Law (Local Law 11 of 2012, NYC Admin. Code §23-502(d)). Public data sets on the City portal "shall be made available without any registration requirement, license requirement or restrictions on their use". The only condition is a possible requirement to identify the source and version.
  - The same records are published on the portal as `4b4i-vvec` "2023 Yellow Taxi Trip Data" and `rwwi-khbc` "2024 Yellow Taxi Trip Data". Both carry attribution "Taxi and Limousine Commission (TLC)" and provenance "official".
  - `download.sh` re-fetches the law page and both metadata records on every run, and re-checks the quoted sentence, the dataset names and the attribution.
- Caveat: the AWS Open Data Registry entry points to the generic NYC.gov Terms of Use. Its IP clause reserves rights in site content, but it does not address public data sets. The accepted `nyc_311_descriptor_u16` relies on the same NYC Open Data basis.
- No personal data: only two per-trip scalars are fetched. No identifiers, timestamps or locations.

## Shape and conversion

- Natural record: one TLC monthly yellow trip-record file, TLC's own publication unit. Each sample is that month's full column in file row order. Nothing is concatenated across months and nothing is tiled.
- Decode path:
  - Thrift compact footer.
  - Per row group, a ZSTD column chunk holding a PLAIN DOUBLE dictionary page plus v1 RLE_DICTIONARY data pages. The build saw 126 dictionary pages and 239 v1 dictionary data pages.
  - The decoder `scripts/tlcpq.py` is a diff-verified copy of the accepted `hf_wmu_ouster_os1_64_range_mm_u32/scripts/owpq.py`.
- Output: the stored DOUBLE bits are written verbatim as little-endian float64.
  - Zero nulls in every month for both columns.
  - No rounding, clipping or outlier filtering. Negative refunds, zeros and absurd values such as fare 335,544.44 and distance 398,608.62 are kept as published.
- Width: TLC's native published binary type is Parquet DOUBLE. Only 23-24% of fare values and about 9% of distance values are exactly representable in float32.
- Within-field composition, recorded by the judge:
  - Every month ends with a contiguous block where fares are mostly off the $0.70 meter lattice: 5-18% on-lattice, against about 92-93% in the rest of the file. Zero and outlier distances are also more frequent there.
  - The block is 2.9% of rows in 2023-07, 4-6% in late 2023 and early 2024, and 8.7-13.4% from 2024-03 onwards.
  - It is consistent with app-booked or upfront-priced yellow trips that TLC appends to each file.
  - It has the same field, USD unit, scale and cents lattice, and it is the publisher's own composition. It is kept as natural heterogeneity, not treated as a bundled regime.

## Accepted output

| series | samples | values | bytes | per-sample values | distinct per month | range |
|---|---|---|---|---|---|---|
| `fare_amount_usd_f64` | 18 | 59,986,326 | 479,890,608 | 2,824,209 - 3,833,771 | 8,660 - 12,265 | -2,261.2 .. 335,544.44 |
| `trip_distance_mi_f64` | 18 | 59,986,326 | 479,890,608 | 2,824,209 - 3,833,771 | 4,320 - 4,986 | 0.0 .. 398,608.62 |

- Total: 36 primary samples, 119,972,652 values, 959,781,216 bytes (96% of the 1 GB cap).
- Median sample: 3,445,428 values.
- Mode: fare 8.6 at 3.7-4.8% of each sample; distance 0.0 at 1.3-3.5%.
- Every value sits on the 0.01 lattice.

## Judge checks

- `gate.py staging/nyc_tlc_yellow_taxi_meter_fare_distance_f64`: PASS, no warnings.
- `bash verify.sh` (run by me): exit 0 in 64 s.
  - Every month is re-decoded from the downloaded chunks, and all 36 samples are byte-identical.
  - The index SHA-256 and the stored-double statistics match.
  - Footer null_count, min and max match for 2024-08 to 2024-12.
  - The manifest totals and the 1 GB cap check out.
- `build.sh` works only from local files: it is gated on `.complete` stamps, and `tlc.py` does no network I/O. `download.latest.log` shows the current `download.sh` completed: 18 months, 150,307,918 range bytes.
- Byte inspection with `struct` on 2023-07, 2024-05 and 2024-12:
  - Quantiles, top values, exponent histograms and float32-exactness all match the claimed quantities.
  - No NaN, Inf or -0.0.
  - Fare top values follow the $3.00 + $0.70 lattice, and the $70 JFK flat fare is present.
- Independent decode check: the two columns are decoded separately, so I tested their per-row relation.
  - Fare~distance correlation is 0.953, 0.938 and 0.909 for 2023-08, 2024-03 and 2024-12.
  - 98.2-98.6% of rows satisfy the meter floor, fare ≥ $3 + $3.50/mile.
  - A shuffled control gives correlation 0.000 and a 67-71% floor pass rate.
- Segment profile along file order: this found the trailing non-meter-fare block described above.
- Rights:
  - I read the downloaded Local Law 11 page (§23-502(d)) and both Socrata metadata records (TLC attribution, official provenance).
  - I fetched the NYC.gov Terms of Use myself; its IP clause is generic site content and says nothing about data sets.
  - The scripts contain no credentials.
- Novelty: `novelty.py` was run through a /tmp wrapper because it crashes on a malformed URL in another recipe.
  - URL and term searches match only this staging recipe and downstream `taxi_pu` / `taxi_do`. I confirmed in `nyc_taxi_locations_collection.sh` that those are u16 PULocationID / DOLocationID from 2024-01..06.
  - The `--type`, `--instrument` and `--archive` queries return 0 matches.
  - The vocabulary has no per-trip fare or distance family.
- Breadth (driver, Strict v2): verdict OK.
  - Fare: nearest family is borealis A123 `cell_current_f64` (fdist 0.387, d_bf 0.82); best_bf 10.49, gap 0.32%.
  - Distance: nearest family is `tr_train:ndbc_wspd` (fdist 0.284, d_bf 0.78); best_bf 6.81, gap 0.24%.
  - No redundant series, sibling clones, fill warnings or interleave warnings.
