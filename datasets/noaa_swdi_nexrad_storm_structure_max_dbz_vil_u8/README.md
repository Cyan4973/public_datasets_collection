# NOAA SWDI NEXRAD Level-III Storm Structure: storm-cell maximum reflectivity (uint8)

This recipe collects one integer storm-cell attribute from the NOAA NCEI
Severe Weather Data Inventory (SWDI, dataset C00773) export of the NEXRAD
Level-III Storm Structure product (`nx3structure`). The WSR-88D ORPG Storm Cell
Identification and Tracking (SCIT) algorithm produces this product. Every
volume scan (about 4 to 10 minutes) lists each storm cell the radar currently
identifies.

- `max_reflect_dbz_u8`: `MAX_REFLECT`, the cell's maximum reflectivity in
  integer dBZ. Values span roughly 20-75 dBZ and peak near 40-45.

The dataset_id still says `_vil_` for historical reasons. The cell VIL
column is **not** emitted. An earlier revision did emit it, but Strict v2
measured that series as a clone of an existing u8 family
(`knmi_uurgeg_hourly_visibility_vv_code_u8`), so it was dropped.

One natural record is the detection stream of one WSR-88D radar (`WSR_ID`) in
one calendar year. It holds one value per distinct storm-cell detection (exact
duplicate export rows removed), in the stored file order.
**Stored order:** the NCEI database-csv export is in ZTIME order, and within
each (WSR_ID, ZTIME) volume scan it lists the cells in non-decreasing
`MAX_REFLECT` order. Each radar-year sample is therefore a ZTIME-ordered
sequence of short ascending runs, one per volume scan. The recipe keeps this
order exactly as stored. It does not sort, canonicalize or shuffle anything
itself. Build and verify both check the invariant: within a radar's kept
stream, consecutive rows with the same ZTIME must have non-decreasing
`MAX_REFLECT`. Any violation fails the run.

## Source and scope

- `https://www.ncei.noaa.gov/pub/data/swdi/database-csv/v2/structure-2016.csv.gz`:
  780,181,608 B, header stamp `File written at Sun Jan 15 02:50:00 EST 2017`.
- `https://www.ncei.noaa.gov/pub/data/swdi/database-csv/v2/structure-2020.csv.gz`:
  889,868,187 B, header stamp `File written at Fri Jan 15 02:56:35 EST 2021`.
- `https://www.ncei.noaa.gov/pub/data/swdi/database-csv/v2/structure-2023.csv.gz`:
  896,699,497 B, header stamp `File written at Mon Jan 15 08:54:20 EST 2024`.

The columns are
`ZTIME,LON,LAT,WSR_ID,CELL_ID,RANGE,AZIMUTH,BASE_HEIGHT,TOP_HEIGHT,VIL,MAX_REFLECT,HEIGHT`.

**Why 2024 is excluded.** `structure-2024.csv.gz` uses a different
serialization. Its cells within a volume scan have no sort key: only about 4%
of multi-cell scans are ascending in `MAX_REFLECT`, which is chance level.
Probes of the heads of 2012, 2015, 2017, 2019-2023 and 2025, and the whole of
2016, all show the ascending order. Mixing 2024 in would combine two
statistical regimes in one series. `download.sh` deletes any leftover
`structure-2024.csv.gz` from the earlier revision.

Three post-dual-polarization years are enough: downstream selection samples
only about 100 MB per family. Other years in the ascending regime (2017, 2019,
2021, 2022) use the same layout and can replace a year if needed.

The recipe does not emit `VIL`, `HEIGHT`, `BASE_HEIGHT`, `TOP_HEIGHT`, `LAT`,
`LON`, `RANGE`, `AZIMUTH` or `CELL_ID`. `VIL` is a clone-flagged u8 stream
(see above). The others are decimal kft heights, coordinates, geometry or
opaque IDs.

## Row policy (shared by build.sh and verify.sh)

1. Skip `#` header lines. The exact column header line must be present.
2. Drop rows that do not have exactly 12 fields.
3. Drop rows whose `ZTIME` is not a 14-digit timestamp inside the file's year.
4. Drop rows whose `WSR_ID` is not a WSR-88D identifier: `^[KP][A-Z]{3}$`
   (CONUS, Alaska and Pacific) or `TJUA` (Puerto Rico). Any other T-prefixed
   ID would be a TDWR and is excluded.
5. Drop rows whose `WSR_ID` is in the explicit alias set
   `EXCLUDED_ALIAS_IDS = {KJUA}` (counter `dropped_alias_id`). `KJUA` matches
   the pattern but is not a WSR-88D site: Puerto Rico's WSR-88D is `TJUA`.
   In 2020, `KJUA` has 12,300 rows. 10,624 of them are exact copies of
   `TJUA` rows at the same ZTIME with only the ID changed, and 4,903 duplicate
   other `KJUA` rows within a scan. It is a relabelled alias, not a separate
   radar.
6. Drop rows where `VIL` or `MAX_REFLECT` is not a non-negative integer token
   of 1-3 digits that is at most 255. `VIL` is only validated, so the kept-row
   set stays well defined. It is not emitted.
7. Drop exact duplicate rows within a volume scan (counter
   `dropped_exact_duplicate_within_scan`). This applies after the filters
   above: a row is dropped if its full 12-field line is identical to an
   earlier kept row of the same `WSR_ID` with the same `ZTIME`. ZTIME never
   decreases within a radar, so a per-radar set of row bodies, cleared
   whenever that radar's ZTIME changes, implements the rule exactly. Nothing
   is deduplicated across scans or on `MAX_REFLECT` alone, and the remaining
   rows keep their stored order. A repeated `CELL_ID` within a scan was
   always an exact full-row duplicate, so these rows are export
   duplication, not separate detections.
8. Radar-years with fewer than 1,000 kept detections are not emitted.

`filtered/<id>/ingest_stats.json` records, per year:
- drop counts by reason (including `dropped_alias_id` and
  `dropped_exact_duplicate_within_scan`, plus duplicates per radar), the
  excluded IDs and the small radar-years;
- the number of ZTIME inversions within a radar (informational only);
- the number of consecutive same-scan pairs and of within-scan
  `MAX_REFLECT` order violations. Any violation fails the build.

## Usage

```bash
bash staging/noaa_swdi_nexrad_storm_structure_max_dbz_vil_u8/download.sh
bash staging/noaa_swdi_nexrad_storm_structure_max_dbz_vil_u8/build.sh
bash staging/noaa_swdi_nexrad_storm_structure_max_dbz_vil_u8/verify.sh
```

`download.sh` fetches the 2016, 2020 and 2023 files, about 2.57 GB in total.
It uses resumable curl (`-C -`, stall-based limits) into `.part` files. For
each file it checks the pinned byte size, the pinned SHA-256 (also on a
cache hit), gzip magic, the "experimental data"
banner, the pinned write stamp, the exact column header and a well-formed
first data row, then runs `gzip -t`. NCEI publishes no checksum, so the pinned SHA-256 values
are the ones observed on the downloaded files; they are also written to
`downloads/<id>/download_inventory.tsv`. If NCEI regenerates a file, the size,
SHA-256 or stamp check fails loudly and the pins must be updated.

`build.sh` streams each gzip once, using the standard library only. It writes
`samples/<id>/max_reflect_dbz_u8/<year>_<WSR_ID>.bin` and
`index/<id>/samples.jsonl`, after clearing the whole samples tree of the
dataset. `verify.sh` re-parses the gzips with a separate text-mode parser and
compares every sample byte for byte. It also:
- applies the KJUA exclusion and the within-scan exact-duplicate rule in its
  own parser and prints the per-year counts;
- fails if any index row or sample file belongs to `KJUA`;
- enforces the within-scan ascending `MAX_REFLECT` invariant;
- checks the index sizes, SHA-256 and min/max;
- checks that only the one series directory exists;
- checks the manifest totals;
- requires at least 100 radar-years per year;
- rejects constant samples and a series with too few distinct values.

## License

The data are NOAA/NCEI federal work (public domain, 17 U.S.C. 105). The ISO
record for C00773 sets Use Constraints that are only an accuracy disclaimer,
with no access or redistribution restriction. Cite NOAA NCEI Severe Weather
Data Inventory (SWDI), C00773. The accepted
`noaa_stormevents_details_2024_f64` recipe uses the same licensing basis, for
a different SWDI product: human Storm Events reports.

## Realized scope

| year | radar-year samples | detections (bytes) |
|---|---|---|
| 2016 | 156 | 33,325,672 |
| 2020 | 159 | 37,927,252 |
| 2023 | 159 | 38,103,369 |
| total | 474 | 109,356,293 |

- One series, `max_reflect_dbz_u8`. Sample sizes range from 7,009 to
  690,813 B, with a median of about 214 KB (213,984 B as the gate computes it over 474 samples; 214,354 B upper median). Values range from 0 to 95 dBZ.
- Drops by reason, from `ingest_stats.json`:

  | year | non-WSR-88D ID | alias `KJUA` | exact duplicate within scan |
  |---|---|---|---|
  | 2016 | 412 | 0 | 23,830 |
  | 2020 | 0 | 12,300 | 62,128 |
  | 2023 | 0 | 0 | 128,779 |

  The 412 non-WSR-88D rows in 2016 have truncated 3-letter IDs, such as
  `KWS` and `KRX`. The 2020 duplicate count excludes the 4,903 `KJUA`
  duplicates, because those rows are already removed by the alias rule (an
  independent scan that included KJUA found 67,031). Duplicates cluster in a
  few radar-years, for example KYUX 2016 (10,063), KCLX 2020 (14,241),
  KVAX 2023 (26,648) and PKJK 2023 (22,743). No other rows were dropped, and
  every radar kept at least 1,000 detections.
- Within-scan order after the filters: there are 29,964,878 (2016),
  34,310,877 (2020) and 34,397,776 (2023) consecutive same-scan pairs, with 0
  `MAX_REFLECT` order violations and 0 ZTIME inversions within a radar.

## Caveats

- NCEI labels the files "experimental data". The values are algorithm
  attributes, not quality-controlled observations.
- The ascending within-scan order is a property of the NCEI export, not of the
  radar algorithm. It is part of the stored representation and is kept as is.
- KIWA 2020 (97,369 detections) contains anomalous high-dBZ output: 7,784
  detections (about 8%) are at 76 dBZ or more, and 652 are at 95 dBZ. They
  are valid integer tokens and are kept as source output.
