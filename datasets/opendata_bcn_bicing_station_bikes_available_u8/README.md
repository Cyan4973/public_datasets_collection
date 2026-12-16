# Open Data BCN Bicing station availability (2024), uint8

Barcelona's city council publishes every GBFS `station_status` snapshot of the
Bicing bike-share system as monthly CSV files in 7z archives on Open Data BCN
(`estat-estacions-bicing`, CC BY 4.0). Snapshots come about every 5 minutes for
roughly 500 stations. This recipe collects calendar 2024 (12 archives, 277 MB
compressed, 3.59 GB of CSV) and emits two homogeneous uint8 series:

| series | source column | meaning |
|---|---|---|
| `mechanical_bikes_available_u8` | `num_bikes_available_types.mechanical` | mechanical bikes docked and available |
| `ebikes_available_u8` | `num_bikes_available_types.ebike` | e-bikes docked and available |

There is one sample per (series, month, station). It holds the station's
counts in `last_updated` order, which works out to about 8,000-8,900 values per
full month.

The other columns are not emitted. `num_bikes_available` is mechanical +
e-bike, and `num_docks_available` is capacity minus bikes, so both are
redundant. The rest are flags, timestamps or constant columns
(`traffic`, `V1` = NA).

## License

CKAN `package_show?id=estat-estacions-bicing` declares `license_id`
`CC-BY-4.0` ("Creative Commons Attribution 4.0",
https://creativecommons.org/licenses/by/4.0/) for the package. Attribution:
Ajuntament de Barcelona, Open Data BCN.

## Source pinning

`discover.sh` resolved `sources.tsv` from the CKAN API using two small range
reads per archive. For each month, `sources.tsv` records the resource id, byte
size, 7z member name, unpacked size, member CRC32 and pack size. All 12
archives have the same shape: one CSV member and one LZMA2 coder, with a plain
end header. All 12 also share the same 15-column header:

```
"station_id","num_bikes_available","num_bikes_available_types.mechanical","num_bikes_available_types.ebike","num_docks_available","last_reported","is_charging_station","status","is_installed","is_renting","is_returning","traffic","last_updated","ttl","V1"
```

## Scripts

- `download.sh`: uses curl with resume (`-C -`) and stall detection. For each
  archive it checks the size, the 7z start and end header CRCs, and the
  pinned member name, unpacked size and CRC (`scripts/sevenz.py`). It also
  checks the `bsdtar -tf` listing and the CSV header line, then records each
  file's SHA-256 in `download_plan.tsv`.
- `build.sh`: streams each member with `bsdtar -xOf`, so nothing is extracted
  to disk, and parses it with the `csv` module. Rows are grouped by
  `station_id` and stably sorted by `last_updated`. Repeated stale snapshots
  are kept and never deduplicated. Station-months with fewer than 288 rows
  (under a day) or with both series constant are skipped. Per-month counts go
  to `filtered/<id>/ingest_stats.json`: rows, rows dropped as blank/NA,
  station-months skipped, station-months re-sorted, and rows where
  `num_bikes_available` ≠ mechanical + e-bike.
- `verify.sh`: re-derives every sample independently. It decodes with the
  pure-stdlib LZMA2 reader in `scripts/sevenz.py` instead of libarchive,
  checks the CRC32 and unpacked size, and splits rows by hand. It then compares
  per-sample SHA-256 against the index, and checks the manifest counts, the
  median length (≥ 1000), that all 12 months are present, and that no output
  is degenerate. It also reports the most frequent value's share of each
  series, to check the fill level.

## Missing values

A row is dropped and counted if its `station_id`, mechanical count, e-bike
count or `last_updated` is blank or `NA`. The same row is dropped from both
series. Rows with a negative mechanical or e-bike count are also dropped
from both series and counted. These are physically impossible operator
glitches: 7,284 rows, all in the e-bike column, values -1 or -2, January to
May 2024 only (524 / 1,482 / 1,047 / 3,500 / 731 per month). The recipe fails
on any other non-integer, on a value above 255, or on a changed header or
field count.

## Realized output (2024)

- 53.2M source rows. 6,152 station-month samples per series (509-516
  stations per month). 53,298,064 values per series, 106,596,128 bytes in
  total.
- Sample length: median 8,630 values, minimum 318. 10 station-months were
  skipped for having fewer than 288 rows, and 5 because both series were
  constant.
- Mechanical: values 0-54, mode 0 at 31.2%. E-bike: values 0-51, mode 0 at
  17.7%. Neither reaches the 80% fill-warning level.
- In 0.14-0.44% of rows per month, `num_bikes_available` ≠ mechanical +
  e-bike (counted in `ingest_stats.json`). This is a publisher inconsistency.
  The two type columns are emitted unchanged.

## Notes

- The archives include `NOT_IN_SERVICE` snapshots. Their counts are still
  published, and they are kept.
- Month boundaries follow the publisher's files. For example, 2024_01 starts at
  2023-12-31T23:59Z UTC, which is 00:59 local time.
