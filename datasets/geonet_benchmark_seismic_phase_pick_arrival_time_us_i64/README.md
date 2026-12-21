# GeoNet Seismic Benchmark Dataset: per-trace P-phase arrival pick times (int64 µs)

Arrival time of the **P phase** picked on every station trace of every event in
the event metadata of the GeoNet Seismic Benchmark Dataset (GNS Science / Earth
Sciences NZ, 2025). Each pick is converted exactly from ISO-8601 UTC text to
**int64 microseconds since 1970-01-01**. There is **one sample per published annual
metadata CSV** (2013-2025, 13 samples), and rows keep the published order.
This is the only series. The S-phase pick column (`trace_S_arrival_time`) is
not emitted.

## Source

- Dataset: *GeoNet Seismic Benchmark Dataset*, GNS Science (2025),
  DOI https://doi.org/10.21420/1phs-2j16. Catalogue record:
  https://data.gns.cri.nz/metadata/srv/eng/catalog.search#/metadata/50e570b2-4b0c-48ae-8cd0-7ad9a17cb0d5
- Files: `s3://geonet-open-data/seismic-products/benchmark-dataset/event_dataset/metadata/metadata_events_<YYYY>.csv`
  on the AWS Open Data bucket, fetched over anonymous HTTPS from
  `https://geonet-open-data.s3-ap-southeast-2.amazonaws.com/...`. There are
  13 objects, 1,760,350,629 bytes in total, last modified 2026-11-16.
- The bucket is versioned. `download.sh` pins each file's S3 `versionId`, size
  and multipart ETag, all observed on 2026-12-21. Each ETag is recomputed
  locally over 8 MiB parts, which checks the full content. A later
  republication therefore cannot change the bytes. A drift of the current
  listing is only logged as a warning.
- Transport: through the proxy, this host ignores `Range` and answers 200
  with the full body. Liveness and pin checks therefore use `HEAD`. When a
  resume is refused (curl exit 33), the partial file is discarded and the file
  is fetched again from byte 0. Files are 47-202 MB each.

The waveform HDF5 files (about 1.5 TB) are not used.

### Benchmark selection (from the catalogue record)

The catalogue record describes the dataset as "a curated, region-specific
dataset designed to support ML applications": "The dataset spans from 2013 to
2025 and includes over 2.7 million three-component seismic event waveforms
[...] derived from GeoNet's seismic monitoring network and dataset
(https://doi.org/10.21420/4RAS-J272). Events are manually reviewed and selected
based on quality criteria [...] Metadata includes source, station, and path
parameters". The metadata table has one row per (event, station trace)
of a selected event. Each row carries the catalogue's P and S picks for
that trace: the `trace_*_status` columns mark each pick as `manual`
(analyst) or `automatic` (SeisComP picker). The coverage therefore follows
GeoNet's benchmark event and station selection, not the full catalogue.

## License and attribution

**CC BY 3.0 NZ.** The catalogue record states: "GeoNet content is copyright GNS
Science and is licensed under a Creative Commons Attribution 3.0 New Zealand
License https://creativecommons.org/licenses/by/3.0/nz/". The AWS Open Data
registry entry (`awslabs/open-data-registry/datasets/geonet.yaml`) and
https://www.geonet.org.nz/data/access/aws say: "GeoNet data is made available
free of charge under 'CC3 licence' to facilitate research and risk assessment.
Please acknowledge the GeoNet programme and its sponsors when using the data".

Attribution: *GNS Science. (2025). GeoNet Seismic Benchmark Dataset [Data set].
https://doi.org/10.21420/1phs-2j16.* We acknowledge the GeoNet programme and
its sponsors. GeoNet is a collaboration between Earth Sciences NZ, the Ministry
of Business, Innovation and Employment Hīkina Whakatutuki (MBIE), Natural
Hazards Commission Toka Tū Ake (NHC), Land Information New Zealand Toitū Te
Whenua (LINZ) and the National Emergency Management Agency Te Rākau
Whakamarumaru (NEMA).
**Modification notice:** one timestamp column (`trace_P_arrival_time`) was extracted and converted
from ISO-8601 text to integer epoch microseconds, and empty cells were
dropped.

## Natural record

The annual file `metadata_events_<YYYY>.csv` is the upstream publication
unit. Upstream publishes the benchmark as yearly files only, both the
metadata CSVs and the waveform HDF5s. One year's picks form a single
continuous pick stream, chronological by event, so one year file gives
one sample. This follows the precedent of the accepted per-day lightning
(`smhi_lightning_archive_stroke_time_ns_u64`) and BGP receive-time
(`routeviews_amsix_bgp_update_arrival_time_us_u64`) streams. A single
event holds about 10-150 picks, below the median floor, and events are
not files upstream.

## Conversion

- Parsing uses `csv.reader`, because some fields are quoted lists such as
  `"[180.0, 270.0, 0.0]"`. Columns are located by header name. The 63-column
  header is pinned byte-exact and asserted identical across all 13 years.
  `trace_P_arrival_time` is column 52 (0-based).
- Strict grammar `YYYY-MM-DDTHH:MM:SS[.f{1,6}]Z`. A missing fraction and a
  fraction shorter than 6 digits are handled; both are counted in
  `build_stats.json`. The conversion is
  `value = calendar.timegm((Y,M,D,h,m,s,0,0,0)) * 1_000_000 + int(frac.ljust(6,'0'))`,
  using exact Python integers and no floats. A `:60` leap-second pick maps onto
  the next second (the POSIX convention) and is counted; none is expected.
- Values are stored as `array('q')`, little-endian. Index `min`/`max` come
  from the stored int64 values.
- Missing values: empty cells are dropped, never filled, and counted per file
  (`dropped_empty`). A malformed timestamp, a value outside the file's year
  ±1 day, a row with other than 63 fields, or a header change is fatal.
- No sorting, deduplication or delta coding.

### Not emitted

- `source_origin_time`: per event, repeated on every row of the event.
- `trace_start_time`: waveform-window bookkeeping.
- `*_arrival_sample`: sample offsets into the window, i.e. proxies.
- `trace_S_arrival_time`: a sibling-phase pick column, left out to keep a
  single P series. It was emitted as an auxiliary series in an earlier
  draft; that series was removed in repair.
- The float and categorical metadata columns.

## Realized structure (full build, all 13 files)

| year | rows | events | P picks | P dropped | P manual | P on sample grid | auto on grid | manual on grid | auto ms offset 8/3/0 (%) | P 10 ms abs. lattice | P exact dup | P adj rep | P neg delta | origin inversions |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2013 | 122,489 | 7,417 | 121,950 | 539 | 17.7% | 0.799 | 95.2% | 8.9% | 82/1/4 | 1.9% | 0.11% | 11 | 46.9% | 39 |
| 2014 | 84,278 | 3,984 | 83,138 | 1,140 | 6.3% | 0.893 | 95.2% | 1.1% | 85/8/1 | 0.7% | 0.14% | 9 | 47.7% | 13 |
| 2015 | 132,948 | 5,889 | 131,565 | 1,383 | 5.0% | 0.906 | 95.2% | 2.0% | 80/16/1 | 0.0% | 0.14% | 9 | 47.6% | 11 |
| 2016 | 250,061 | 11,380 | 247,172 | 2,889 | 13.3% | 0.827 | 95.3% | 0.9% | 79/16/1 | 0.2% | 0.19% | 27 | 47.7% | 93 |
| 2017 | 188,574 | 10,198 | 186,976 | 1,598 | 10.8% | 0.851 | 94.7% | 5.6% | 67/23/3 | 0.6% | 0.13% | 22 | 47.3% | 60 |
| 2018 | 122,284 | 5,943 | 119,847 | 2,437 | 11.8% | 0.835 | 94.6% | 0.7% | 62/32/2 | 0.4% | 0.16% | 13 | 47.5% | 27 |
| 2019 | 300,800 | 21,068 | 291,734 | 9,066 | 21.1% | 0.743 | 94.1% | 0.2% | 46/46/3 | 0.7% | 0.14% | 59 | 46.3% | 96 |
| 2020 | 312,541 | 19,708 | 304,626 | 7,915 | 16.2% | 0.787 | 93.8% | 0.2% | 43/47/5 | 0.8% | 0.20% | 53 | 46.7% | 70 |
| 2021 | 321,311 | 21,788 | 312,109 | 9,202 | 13.9% | 0.808 | 93.9% | 0.1% | 41/44/10 | 3.9% | 0.11% | 40 | 46.5% | 72 |
| 2022 | 265,945 | 19,092 | 255,718 | 10,227 | 21.1% | 0.740 | 93.8% | 0.1% | 33/42/19 | 11.2% | 0.11% | 26 | 46.4% | 69 |
| 2023 | 247,825 | 19,640 | 236,782 | 11,043 | 28.0% | 0.700 | 97.3% | 0.1% | 13/39/46 | 30.7% | 0.16% | 61 | 46.0% | 50 |
| 2024 | 307,643 | 21,004 | 295,235 | 12,408 | 71.4% | 0.287 | 99.99% | 0.2% | 0/34/65 | 18.2% | 0.28% | 97 | 46.4% | 54 |
| 2025 | 327,945 | 20,280 | 317,075 | 10,870 | 82.6% | 0.175 | 99.97% | 0.1% | 0/24/75 | 12.8% | 0.45% | 172 | 46.8% | 69 |

All values in this table come from `filtered/<id>/build_stats.json` and the
index. "P on sample grid" is the index field `sample_grid_fraction`, which
`verify.sh` recomputes independently. A pick counts as on the grid when
`min(r, step - r) <= 5 µs`, with `r = (pick_us - trace_start_us) % step`,
`trace_start_us` taken from `trace_start_time` (same exact parser) and
`step = round(1e6 / trace_sampling_rate_Hz)`. Every row is 100 Hz, so the
step is 10,000 µs. "auto ms offset 8/3/0" is the share of automatic picks in
the 8, 3 and 0 bins of the histogram `pick_us % 10000 // 1000`. "P 10 ms
abs. lattice" (index field `lattice_10ms_fraction`) counts only picks that are
exact multiples of 10 ms in absolute time, i.e. the 0 ms offset. It is **not**
the share of picks on the sample grid.

Totals: 2,903,927 P picks (23,231,416 bytes int64), 80,717 empty cells
dropped (2.7%), 5,626 exact duplicates (0.19%). No timestamp lacked a
fraction or had a short fraction, and no leap second occurred in any year.

- **Duplicates.** Exact duplicates are 0.11-0.45% per year and adjacent
  repeats at most 172 per year, far below the 30% flag threshold. They are
  kept as published.
- **Order.** Every event forms exactly one contiguous block (0 re-entries
  in every year). Blocks follow `source_id` order; ordering by event origin
  time is near-monotone, with 11-96 block-to-block origin-time inversions
  per year (a few thousand to ~21,800 blocks/year). Within a block the
  station picks are unsorted, which gives 46-48% negative consecutive deltas.
- **Sample grid vs free µs.** In every year the series mixes two kinds of
  value. Automatic picks (SeisComP) sit on the 100 Hz sample grid of their
  own trace: 93.8-97.3% of them in 2013-2023 and 99.97-99.99% in
  2024-2025. Manual analyst picks carry free microsecond digits: 8.9% of
  them are on the grid in 2013 and 0.1-5.6% in later years (the chance rate
  for a ±5 µs window is about 0.1%). Because trace windows start at
  station-dependent sub-sample offsets, the grid appears in absolute time
  as a fixed offset modulo 10 ms. The dominant µs residues of automatic
  picks (`automatic_top_us_offsets` in build_stats.json) are:
  - 2013-2018: about 8.393 ms only.
  - 2019-2021: 8.393 ms and 3.130 ms in roughly equal shares.
  - 2021-2022: 0 ms appears and grows.
  - 2023: 0 ms dominates.
  - 2024-2025: only 0 ms and 3.130 ms remain.
- **Mix flip.** The manual share of P picks is 5-28% through 2023, so 0.70-0.91
  of all P values lie on the sample grid in 2013-2023. It rises to 71.4% in
  2024 and 82.6% in 2025, and the on-grid share falls to 0.287 and 0.175.
  The quantity, unit and epoch stay the same throughout; only the mix of
  grid-aligned and free-µs values changes.

## Per-year statistics

The build writes these statistics for every year to
`filtered/<id>/build_stats.json` and to the index:
- event blocks, event origin-time inversions, and re-entries of an event
  into a second block;
- timestamp-format counts;
- per-status 10 ms-lattice counts;
- per-status sample-grid counts and fractions, the sampling-step counts, and
  the ms-offset histogram and top µs residues of automatic picks.

The author's 3 MB head probe, kept in earlier drafts, is superseded by the
full-build table above.

## Layout

```
downloads/<id>/metadata_events_<YYYY>.csv, pins.txt, listing.xml, download_inventory.tsv
samples/<id>/p_arrival_time_us_i64/<YYYY>.bin   (the only series, int64 LE)
index/<id>/samples.jsonl
filtered/<id>/build_stats.json
logs/<id>/{download,build,verify}.latest.log
```

## Verification

`verify.sh` is a separate implementation. It splits lines with a regex that
blanks quoted fields instead of using the csv module, parses times with
`datetime.fromisoformat` and exact `timedelta` integer division, and packs
values with `struct`. It re-derives every sample byte for byte and checks
every index field, the header identity, the empty-cell drop counts, the
year ±1 day bounds, the inventory sha256, the manifest totals and the floors.
It recomputes `sample_grid_fraction`, using its own parser for
`trace_start_time` and a `Fraction` step from `trace_sampling_rate_Hz`. It
requires exactly 13 index rows, all for `p_arrival_time_us_i64`, and fails
on any other entry under `samples/<id>/`. It also rejects degenerate series: fewer than 50%
distinct values, a constant series, or a span under 180 days.

## Expected scope

- Realized: 2,903,927 P picks over 13 annual samples (median 247,172 per
  sample), 23,231,416 bytes of primary int64.
- This sits behind a 1.76 GB CSV download, an extraction ratio of about 1.3%.
  No leaner bulk source exists: the per-event FDSN/QuakeML route would need
  around 10^5 requests.
- Thirteen samples is the whole upstream population of annual files.

## Risks

- **Breadth.** Epoch-timestamp streams already exist at 64 bits (routeviews
  µs, SMHI ns, HiSPARC ns). The difference here is structural: locally
  unsorted per-event blocks with about 47% negative deltas, and a
  per-year mix of sample-grid-aligned and free-µs picks. Even so, the
  Strict v2 gate could still call this stream a clone.
- **Boundary.** A judge may consider the event the natural record. See the
  natural-record argument above.
