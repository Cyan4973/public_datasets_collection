# Rijden de Treinen: Dutch train departure delay (minutes), uint8

Per-stop **departure delay in whole minutes** of every passenger rail service
in the Netherlands. The source is the `Stop:Departure delay` column of the
[Rijden de Treinen train archive](https://www.rijdendetreinen.nl/en/open-data/train-archive),
which archives the NS real-time departure feed. There is one uint8 sample per
published monthly file, `services-YYYY-MM.csv.gz`, for 2023-01..2026-11
(all 47 monthly files, 47 samples).

Source: **Rijden de Treinen** (CC BY 4.0). The page says: "This dataset is
released under the Creative Commons Attribution 4.0 license. This means that
you can use the data for any purpose, as long as you mention Rijden de Treinen
as the source."

## Source

- `https://opendata.rijdendetreinen.nl/public/services/services-YYYY-MM.csv.gz`
  - 47 files, 1,531,978,839 bytes in total
  - each file is pinned by size, nginx ETag and Last-Modified in
    `scripts/pinned_files.tsv` (HEAD on 2026-12-16)
- The publisher updates the archive yearly and re-issues older files. All
  files from 2023-01 to 2025-03 carry an mtime of 13-Apr-2025. `download.sh`
  refuses a changed size or ETag unless `ALLOW_REISSUE=1`.
- The publisher gives no checksums, so `download.sh` records the sha256 of
  each file in `downloads/<id>/download_inventory.tsv`. A filled `sha256`
  column in the pin is enforced.
- The annual roll-ups (`services-2019.csv.gz` .. `services-2025.csv.gz`)
  duplicate the monthly files and are never fetched.
- The CSV has 20 columns, one row per stop of one service on one date. Rows
  are grouped by service, with stops in route order.

## Row policy (`scripts/rdt_delay.py`)

The rules are applied in this order. The first rule that matches counts the
drop in the index.

1. A row without exactly 20 fields is fatal.
2. A replacement service is dropped (`rows_replacement_dropped`): a
   `Service:Type` containing `bus` or `ipv trein` (case-insensitive, dots ignored). These are
   `Stopbus ipv trein`, `Snelbus ipv trein`, `Taxibus ipv trein` and
   `Metro ipv trein` (spelled `Metro i.p.v. trein` in 2023). The metro replacements are 100% zero.
3. `Service:Completely cancelled == true` is dropped.
4. `Stop:Departure cancelled == true` is dropped. These rows carry a filler
   delay of 0.
5. An empty `Stop:Departure delay` is dropped. No departure was scheduled
   there (the terminal stop).
6. A delay that is not an integer is fatal.
7. A delay outside 0..255 is dropped and counted (`rows_out_of_range_dropped`).
   More than 1e-3 of the candidate values is fatal. The realized maximum is
   2.6e-4: from 2026-06 to 2026-10, DB train 20236 (Stoptrein) publishes a
   service date one day after its stop times, so its delays read 1440 + the
   real delay. The remaining cases are scattered long delays of night and
   international trains.
8. **No-real-time groups** (per month, over the rows kept by 1-7). A
   `(Service:Company, Service:Type)` group with at least 1,000 rows and a
   zero share of at least 0.999 is dropped whole
   (`rows_no_realtime_group_dropped`). Such a group has no real-time coverage,
   so every delay is a placeholder 0. The rule is data-driven, because company
   labels are truncated and change over time (`DB`, `Deutsche B`, `stoptrein`
   in lower case in 2023). From 2023-01 to 2026-02 it catches exactly
   DB / Deutsche B `Stoptrein` every month (22.7-33.7 k rows, 8 nonzero values
   over all those months, all in 2025-04). From 2026-03 DB Stoptrein carries
   real-time data (zero share 0.37-0.67), so the rule drops nothing and those
   trains are kept.
9. **Feed outages** (per month, over the rows kept by 1-8). Rows are grouped
   by the scheduled-departure hour key `Stop:Departure time[:13]`, the
   published local string, e.g. `2024-07-09T06`. Every row in an hour with at
   least 300 rows and a zero share of at least 0.95 is dropped
   (`rows_feed_outage_dropped`). Over all 47 months it catches only:
   - 2024-04-02T06..04-03T09 (24 hours, 66,521 rows)
   - 2024-07-08T21..07-11T08 (48 hours, 123,224 rows)
   - 2025-09-22T23 and 09-23T00 (3,331 rows)
   - 2025-12-17T12..T15 (12,016 rows)
10. Otherwise the row's delay is written as one uint8.

Rules 8 and 9 need the whole month, so the per-row survivors are buffered
first. The emitted values keep the publisher's row order. The dropped groups
and hours of every month are listed in `filtered/<id>/ingest_stats.json` and
in the verify log.

Residual: hours at the edge of an outage that stay below the 0.95 cut are
kept, so a few thousand placeholder zeros remain. Examples are the ramp-in
hour 2024-07-08T20 (94.6% zeros) and the recovery hour 2024-07-11T09
(92.6%), and the isolated hour 2023-09-12T12 (94.5%, 2,869 rows, with
neighbouring hours at about 0.77), which is probably a short feed glitch.
Other quiet or disrupted hours also reach 0.88-0.946 (e.g. the early hour
2024-04-10T05 at 94.6%, 2025-08-08T10 at 92.7%, 2026-10-07T11 at 90.4%), so a
lower cut would start removing genuine measurements.

International services (ICE, Eurostar, Nightjet, EuroCity, European Sleeper)
keep **all** of their stops, including stops outside the Netherlands, in every
month. The archive has no country column, and those delays come from the same
NS feed.

Rows stay in the publisher's order and are never sorted. Arrival delay and
`Service:Maximum delay` are not emitted: the first nearly duplicates the
departure delay and the second is derived from it.

## Output

- `samples/<id>/departure_delay_minutes_u8/services-YYYY-MM.bin`: raw uint8,
  about 1.5 M values per month.
- `index/<id>/samples.jsonl`: one row per month with the standard fields,
  plus sha256, min, max, zero fraction and every drop counter.
- `filtered/<id>/ingest_stats.json`: per-month counters and the kept
  service-type histogram.

## Verification

`verify.sh` re-derives every month with an independent decode: raw `zlib`
streaming with multi-member support, its own line splitter, and columns found
by header name. It applies its own implementation of the group and hour rules
(`collections.Counter` passes, with the hour key taken as the part of the
departure time before the first `:`). It then compares bytes, sha256, counts,
min/max, every drop counter, the dropped group and hour lists in
`ingest_stats.json`, and the manifest totals.

It fails a month that has fewer than 500 k values, fewer than 20 distinct
values, or one value at 95% or more. It warns when the zero fraction reaches
0.80 and prints the mean and lag-1 autocorrelation per month.

The parser was self-tested on a real-data prefix plus synthetic edge rows:
quoted commas, escaped quotes, Unicode, multi-member gzip, bus rows,
cancelled services, and the out-of-range values 300 and -3.

## Expected character

Probes of 2024-01, 2024-06 and 2025-12:

- 59-71% zeros
- geometric tail up to about 150 minutes
- lag-1 autocorrelation about 0.7-0.77, from the delay carried along each
  service

## Realized output

Build of 2026-12-16 over all 47 monthly files (2023-01..2026-11):

- 47 samples, 68,935,137 uint8 values = 68,935,137 bytes (from 86,088,712
  source rows)
- 1,242,466 (2023-02) to 1,610,286 (2026-03) values per month
- zero fraction 0.532 (2023-11) to 0.735 (2026-07), 0.676 overall. All months
  are below the 0.80 warning.
- lag-1 autocorrelation 0.737-0.818; max 255 in several months
- drops over all months: 1,173,462 no-real-time rows, 205,092 feed-outage
  rows, 1,750 out-of-range rows
- build and verify agree byte for byte on all 47 months, and
  `tools/autocollect/gate.py` passes

All 47 files are pinned by sha256 in `scripts/pinned_files.tsv`; the 23 added
in repair 1 were filled from the first download's inventory.
