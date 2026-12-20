# TfL Santander Cycles journey durations (ms), 2023-2025, uint32

Per-journey hire durations from London's Santander Cycles docking-station
hire system, as published by Transport for London in the
`JourneyDataExtract` CSVs at <https://cycling.data.tfl.gov.uk/usage-stats/>.
The primary series is the publisher's `Total duration (ms)` column, stored
unchanged as little-endian `uint32`. Each extract file gives one sample (the
publisher's weekly or half-monthly release unit), with values in file row
order.

Powered by TfL Open Data.

## Scope

- Files 351..434 (85 files; number 378 is used twice, for 01-14 Aug and
  15-31 Aug 2023). Their extract periods cover 2023-01-02 to 2025-12-31.
  This is the full calendar window 2023-2025, minus 2023-01-01, which sits in
  file 350 (26 Dec 2022 - 01 Jan 2023) and is not taken.
- Why this window: the new 11-column schema with millisecond durations
  starts at file 335 (Sep 2022). The bucket now runs to file 444 (May 2026),
  and 335..444 total 5.37 GB, which is over the 5 GB download cap.
  2023-2025 is the largest set of whole calendar years that fits: 4.35 GB
  downloaded, 26,327,416 kept journeys (of 26,327,791 rows), 105,309,664 bytes
  of primary output.
- Files 334 and earlier use the old `Rental Id, Duration` schema, which has
  second-resolution durations. They are never mixed in. Every file's header
  must hold exactly the 11 new-schema column names.
- Column order differs between files (e.g. 434 moves the station columns), so
  columns are located by name. Quoting also varies (401 is unquoted).
- File names can overlap by a day (e.g. 419 `..-14May2025` and 420
  `14May2025-..`). Probes of the boundary rows show the data itself does not
  overlap: 420 starts at 15 May 00:00.

## Quantity

Durations are true millisecond values: in a probe of file 360, 114,106 of
118,541 values were distinct. Typical journeys are 2^17-2^21 ms (2-35 min),
with a heavy multi-day tail. CLASSIC and PBSC_EBIKE journeys are kept
together as one population (one hire system, unit and generation process).
The e-bike share grows over the window (about 8% in Jan 2023, about 21% in
Dec 2025).

Values of 2^32 ms or more (more than 49.7 days, i.e. lost or unreturned bikes;
one probe row had 4,808,275,145 ms = 55.6 days) cannot be stored in uint32.
They are dropped and counted per file. Blank durations are dropped and
counted too. More than 0.1% dropped rows in a file is fatal. Each kept value
is cross-checked against the human-readable `Total duration` text
(`1h 27m 29s`) to within 1 s. In probes the text equals floor(ms/1000) on
every row. Mismatches are counted, never silently dropped, and are fatal
above 0.1% per file. Counts are in
`filtered/<id>/ingest_stats.json`.

Realized build (2026-12-19): 85 samples, 26,327,791 rows, 26,327,416 kept
values (105,309,664 bytes). 184 blank durations and 191 durations of 2^32 ms
or more were dropped, nearly all in files 421, 422 and 426, at most 0.03% of
any file. There were 0 text mismatches. Per-file minimums are 369-1,759 ms.
Several files hold kept values close to 2^32 (up to 4,244,198,824 ms), so the
uint32 limit cuts off the far tail, which affects under 0.001% of rows.

Not emitted: journey `Number`, station numbers, bike numbers (all IDs),
timestamps and station names.

## Source pinning

`sources.tsv` pins every file by S3 key, size, ETag and multipart part size.
The part size is 17,179,870 bytes, read from `HEAD ?partNumber=1`; it
reproduces the ETag of file 360 and fits the part counts of all 85 files.
`download.sh` resumes with `curl -C -` and uses stall-based limits
(`--speed-limit/--speed-time`, no `--max-time`). It recomputes the S3 ETag
locally, checks the header, and records SHA-256 values in
`downloads/<id>/download_plan.tsv`. `discover.sh` documents how the listing
was resolved (2026-12-19).

## Scripts

- `download.sh`: fetches and validates the 85 CSVs (4,348,435,514 bytes).
- `build.sh`: runs `scripts/tfl_journeys.py build` and writes the samples,
  the index and the ingest stats.
- `verify.sh`: runs `scripts/tfl_journeys.py verify`. It re-derives each
  sample through a separate `csv.DictReader` path, compares the bytes, and
  checks the index fields, min/max, sha256 and duplicate samples. It rejects
  constant samples and samples with fewer than 1000 distinct values, and
  checks the manifest `sample_count`/`total_size_bytes`.

## License

TfL Transport Data Service licence, based on OGL v2.0
(<https://tfl.gov.uk/corporate/terms-and-conditions/transport-data-service>).
It allows copying, publishing, distribution, adaptation and commercial and
non-commercial exploitation, with the attribution "Powered by TfL Open Data".
TfL's open-data page lists "Cycle Hire trip data" at cycling.data.tfl.gov.uk.
The licence's anti-scraping exemption covers the Oyster, Congestion Charging
and Santander Cycles *customer websites*, not this published bucket.
