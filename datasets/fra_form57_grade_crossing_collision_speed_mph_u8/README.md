# FRA Form 57 grade crossing collision speeds (mph, uint8), 1975-2025

Per-incident collision speeds from the Federal Railroad Administration's
Highway-Rail Grade Crossing Accident/Incident Reports (Form FRA F 6180.57),
published on the U.S. DOT open-data portal as Socrata view
[`7wn6-i5b9`](https://data.transportation.gov/Railroads/Highway-Rail-Grade-Crossing-Incident-Data-Form-57-/7wn6-i5b9).

Two primary uint8 series, one sample per report year (the `year` column),
1975-2025, values in report order (incident date, then report key):

| series | source field | meaning |
|---|---|---|
| `train_speed_estimated_mph_u8` | `trainspeed` where `estimatedrecordedspeedcode = 'E'` | railroad's estimate of the train speed at impact |
| `vehicle_speed_estimated_mph_u8` | `estimatedvehiclespeed` | estimate of the highway user's speed at impact |

Both are human estimates in integer mph with strong heaping at multiples of 5
over a skewed tail. Train speeds marked `R` (read from an event recorder, about
44k rows) come from a different measurement process and are excluded, as are
rows with a null code. They are not mixed back in to raise volume.

## License

The view metadata (`api/views/7wn6-i5b9.json`) declares
`"licenseId": "PUBLIC_DOMAIN"` (`"license": {"name": "Public Domain"}`) and
`provenance: official`. The Common Core block gives Publisher "Federal Railroad
Administration" and Rights "public". This is a U.S. Government work.
`download.sh` re-checks these fields on every run and aborts if they change.

## Acquisition

The `rows.csv` bulk export returns HTTP 410, so `download.sh` sends one SODA
`/resource/7wn6-i5b9.csv` query per year:

- `$where=year='YYYY'`, `$order=date,reportkey,:id`, `$limit=50000`, with an
  11-column `$select`: year, date, reportkey, railroadcode, incidentnumber,
  hour, minute, gradecrossingid, trainspeed, estimatedrecordedspeedcode,
  estimatedvehiclespeed. No narrative or age/gender columns are requested.
- No `$offset` paging. The largest year has about 13.6k rows, and the script
  fails if a year ever reaches the limit.
- Server `count(*)` for the year is taken before and after each fetch. The
  fetched row count must equal both, else that year is refetched.
- The `$group=year` table and the total `count(*)` are taken at the start and
  end of each pass. The group sum must equal `count(*)`, and each kept year
  must match the end table, else that year is refetched (up to 3 passes).
- Each run writes `snapshot.tsv` (per-year rows, code-E count, vehicle
  non-null count, bytes, sha256, fetch time, rowsUpdatedAt) and
  `snapshot.json` (combined sha256 and totals).
- Counts are compared against the authoring-time counts in
  `scripts/authoring_counts.tsv` (2026-12-23, rowsUpdatedAt 1798014609).
  Drift is reported but not fatal, because FRA revises historical rows.

`year` is a text column in SoQL. Years are iterated numerically in the shell
and fetched with exact string equality, so lexical SoQL ordering is never
relied on.

Expected download: about 25 MB (51 CSVs, about 100 bytes per row).

## Scope

- Report years 1975-2025, 51 samples per series.
- 2026 is excluded because it is a partial year at authoring time (1,614 rows,
  1,123 code-E train speeds). The claim is 1975-2025, not 1975-2026.
- Authoring-time totals for 1975-2025:
  - 250,312 rows.
  - 204,394 code-E rows with a non-null train speed.
  - 222,278 non-null vehicle speeds.
- Expected output: about 204.4k train values and 222.3k vehicle values,
  about 426 KB in total. The manifest's `sample_count` and `total_size_bytes`
  are updated to the realized build.
- Per-year code-E counts fall from 11,653 (1978) to 1,018 (2009), which is the
  tightest year. Build fails if any sample has fewer than 1,000 values.

## Conversion and policies (shared by build.sh and verify.sh)

1. **Order.** Each year's rows are sorted by the string tuple (date,
   reportkey, railroadcode, incidentnumber, hour, minute, gradecrossingid,
   trainspeed, code, vehicle speed). A null date sorts first. Output bytes
   therefore depend only on row content, not on Socrata's internal row ids.
2. **Duplicates.** `reportkey` is not unique: 251,902 distinct keys for
   251,926 rows, with 23 repeated keys. Some repeats are exact double entries
   (for example ARRT060197608 and IMRL2002001200208), while others are
   different incidents sharing a key (for example BNSOBNSO012620202601, with
   two dates and two crossings).
   - Rows identical in all 11 fetched fields are kept once. Their keys are
     listed in the index under `exact_duplicate_rows_dropped`.
   - Rows that share a key but differ in any field are kept.
3. **Values.** Empty cells are skipped and counted (`null_skipped`).
   - A decimal with a non-zero fraction is dropped and logged with its report
     key (`nonint_dropped`). Tenths of mph appear only from 2024 on: 12 rows
     table-wide, and only one is a code-E row within scope (NCRC 2025, 9.5).
   - An integer above 255 is dropped and logged with its report key
     (`over_u8_dropped`). These are keying errors: 310 and 750 mph code-E
     trains, and 404, 409 and 510 mph vehicles.
   - Everything else is stored unchanged as uint8, including 0.
   - The vehicle series has a 0 share of about 30-38% per year. Build and
     verify reject any sample where one value reaches 80%, with fewer than 10
     distinct values, or with fewer than 1,000 values.
4. **Output.** `samples/<id>/<series>/YYYY.bin` holds raw uint8. The index
   `index/<id>/samples.jsonl` adds per sample: report_year, the source CSV and
   its sha256, source_rows, eligible_rows, the drop lists, min, max, distinct,
   zero_count, top_value, top_share, mult5_share and sha256.

`verify.sh` re-parses the CSVs with a hand-written regex parser (no `csv`
module) and dedupes with a set. It then:
- re-derives each sample and compares bytes and sha256;
- re-checks the CSV checksums recorded by `download.sh`;
- recomputes every index statistic and the drop and null accounting;
- checks the manifest totals;
- fails if the two series are byte-identical in any year.

## Risks and caveats

- **Strict v2.** Both series are near-iid record-order integer streams. They
  may sit close to other u8 record columns (delay minutes, taxi times,
  magnitude tenths). Digit heaping is the main differentiator and has not been
  tested against the gate yet. If one series comes out as a clone, ship only
  the other.
- **Live table.** Rerunning on another day may change counts slightly. The
  snapshot files record what was fetched.
- **Small volume.** Primary output is about 426 KB, but it is the entire
  population of reports.
