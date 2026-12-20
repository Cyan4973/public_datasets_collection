# pudl_epamats_hourly_unit_mercury_mass_lbs_f64

This recipe collects US EPA Mercury and Air Toxics Standards (MATS) hourly emissions, as
published by Catalyst Cooperative's PUDL project (CC-BY-4.0). The series is
**hg_mass_lbs**: the pounds of mercury emitted at the stack in each operating
hour of a coal- or oil-fired electric generating unit. It comes from the
40 CFR 63 Subpart UUUUU Hg CEMS and sorbent-trap monitoring systems. Each sample is one
EPA emissions unit (`plant_id_epa` + `emissions_unit_id_epa`) over one
reporting `year`: its hours with measurement code `Measured`, in
`operating_datetime_utc` order. Values are native Parquet DOUBLE, copied bit-exactly
to little-endian float64.

## Source

- Object: `https://s3.us-west-2.amazonaws.com/pudl.catalyst.coop/v2026.12.0/core_epamats__hourly_emissions.parquet`.
  The bucket is anonymous and not requester-pays, and the release prefix is versioned. The object is
  545,809,769 B with multipart ETag `09bb6ea51a8c1b2b53bcbbc6490f53ca-11`, last modified 2026-12-09.
  It was written by Polars 2.2.0 with ZSTD and holds 39,778,440 rows in 398 row groups of 100,000 rows,
  covering 2015 to 2026. When pinned, `stable/` served the same object (same size and ETag). The
  recipe uses the versioned key.
- `resources.tsv` pins the key, size, ETag, footer length, footer SHA-256, row count, row-group count
  and the byte total of the needed chunks. `discover.sh` re-resolves it (`RELEASE=...`).
- License: `v2026.12.0/pudl_parquet_datapackage.json` (SHA-256 pinned) names CC-BY-4.0 at package level
  and on `core_epamats__hourly_emissions`. The PUDL README says: "The PUDL data and documentation are
  published under the Creative Commons Attribution License v4.0 (CC-BY-4.0)." The underlying EPA
  CAMPD MATS data are US federal works. `download.sh` re-checks the license entries, the resource path,
  the primary key and the types of the six used fields.

## Acquisition (`download.sh`)

Only six column chunks per row group are range-fetched: `plant_id_epa`,
`emissions_unit_id_epa`, `year`, `operating_datetime_utc`, `hg_mass_lbs` and
`hg_mass_measurement_code`. That is 2,388 ranges and 186,281,765 B, plus the 1,161,452 B footer
and the 3.36 MB datapackage: 190,806,452 B in total, about a third of the object.
Every range must return the pinned ETag, the object size and the exact chunk length. The
footer must match its SHA-256. When all chunks are present, `scripts/mats.py check` decodes
everything and checks row counts and the expected scale. Only then is
`.complete` written. Re-runs skip chunks that are already complete.

## Decode

`scripts/matspq.py` is the accepted `pudl_ferc_eqr_*` `eqrpq.py` pure-stdlib Parquet
reader (Thrift compact, ZSTD via Python 3.14 `compression.zstd`,
PLAIN/RLE_DICTIONARY, RLE/bit-packed definition levels, v1/v2 data pages) with
INT64 added. The file uses dictionary pages plus one RLE_DICTIONARY v1 data page for the key
columns, and a single PLAIN v1 data page per row group for the DOUBLE columns.
`scripts/selftest_matspq.py` builds synthetic INT64, DOUBLE and BYTE_ARRAY chunks
(uncompressed and ZSTD, dictionary, PLAIN, overflow and v2 layouts, nulls, extreme values)
and checks that corrupted chunks are rejected. It runs before every download, build and verify.

## Record and policy

- Record: `(plant_id_epa, emissions_unit_id_epa, year)`. `year` is PUDL's reporting
  year, so the first UTC hours of 1 January can belong to the previous year.
  The file is ordered by reporting quarter, then plant. A unit-year therefore
  spans about four row groups and is reassembled across them. Rows are ordered by
  `operating_datetime_utc`. Units are never stitched together. A duplicate timestamp
  (the table's primary key) is fatal.
- Measurement-code choice: keep only `hg_mass_measurement_code == 'Measured'`.
  In three probe row groups (2015/16, 2020 Q2 and 2026 Q2, 278,440 rows), the non-null values were
  `Measured` 164,891, `Startup or Shutdown` 2,983 and null code 1,613. The full file also has
  `Manually Calculated` hours (181,500 with a value), which are excluded too.
  Startup/shutdown hours follow different reporting rules under MATS, and null-code hours
  cannot be attributed, so both are excluded to keep a single measured regime.
  Null-hg hours (`Unavailable`, null code and a few others, about 39% of rows) are skipped.
  The time axis has gaps. For each sample the index records `unit_year_rows`,
  `null_hg_rows_dropped` and `non_measured_rows_dropped`.
- Unit-years are dropped (not merged) when they have fewer than 1,000 kept hours, a
  constant value, or one value covering at least 50% of the hours.
  `ingest_stats.json` counts each case and lists the dominant-value drops.
  verify also rejects any sample that is at least 50% zeros. In the probe, the median
  zero share was 0% and the maximum 21%.
- Not emitted: the Hg rate columns (derived ratios), `gross_load_mw` (overlaps
  `epa_campd_hourly_unit_gross_load_mw_u16`), `heat_content_mmbtu`, and the sparse HCl
  columns.

## Output

- `samples/<id>/hg_mass_lbs/<year>_p<plant>_u<unit>.f64`: raw little-endian float64. Unit-id
  bytes outside `[A-Za-z0-9-]` are written as `~XX`, e.g. `**1` becomes `~2A~2A1`.
- `index/<id>/samples.jsonl` holds one row per sample: plant, unit, year, first/last UTC hour, per-unit-year
  drop counts, zero count, stored-float64 min/max and SHA-256.
- `filtered/<id>/ingest_stats.json` holds row counts by (code, null), drop counts, per-year totals and
  decode page statistics.

Realized scope (full build, 2026-12-20): **4,460 samples, 24,148,097 float64 values, 193,184,776 B**.
Value counts per sample range from 1,004 to 8,690 (median 5,689.5). By year: 2015 250 (fewer units
qualify in the first MATS compliance year), 2016 500, then down to 291 in 2026 as coal units retire.
The 2026 data run through 2026-09-30, so that year is partial. Hours span 2015-01-01T07:00Z to 2026-10-01T06:00Z.

Row accounting over all 39,778,440 rows (code | hg null?):
`Measured`+value 24,374,669 (kept); `Measured`+null 15,189; `Startup or Shutdown`+value 369,345;
`Manually Calculated`+value 181,500; null code + value 464,629; null code + null 13,338,013; `Unavailable`+null 1,034,785;
`Startup or Shutdown`+null 310. 'Manually Calculated' hours (substitute values, not monitor output) are
excluded together with startup/shutdown and null-code hours. Of the unit-years with Measured hours,
474 were dropped below 1,000 hours, 22 for one value covering at least 50% (listed in `ingest_stats.json`),
and none for being constant; 24,148,097 of the 24,374,669 Measured values end up in samples.
1,385 kept unit-years were not already time-ordered in file order and were stably re-sorted. There were no duplicate timestamps.

Values: global min -1.98288e-05, max 26.8308 lb/h. Four negative values come from the source and are kept as
reported. The maximum is a rare spike, also kept, since no clipping is applied. Zero share per sample: median 0%,
p90 4.5%, p99 29%, max 48.7%. 95 samples have more than 20% zeros.

## Scripts

| script | role |
|---|---|
| `discover.sh` | maintenance: re-resolve `resources.tsv` (HEAD + footer ranges) |
| `download.sh` | license evidence, pinned footer and column-chunk ranges, full decode validation |
| `build.sh` | local decode, filter, unit-year grouping, sample/index/stats emission |
| `verify.sh` | independent re-derivation (flat arrays, counting sort, time argsort), byte/index/manifest/floor checks |
