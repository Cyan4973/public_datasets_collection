# FMCSA Company Census: carrier self-reported annual vehicle miles (MCS150_MILEAGE), uint32

One little-endian uint32 sample per MCS-150 mileage year, 2000-2025
(26 samples). Each sample holds the `mcs150_mileage` of every carrier in the
FMCSA MCMIS Company Census File whose `mcs150_mileage_year` is that year, in
ascending USDOT-number order. `mcs150_mileage` is the total annual vehicle
miles the carrier declared on Form MCS-150 (Motor Carrier Identification
Report), in whole miles.

- Source: FMCSA MCMIS Company Census File on the U.S. DOT open-data portal,
  Socrata view `az4n-8mr2`
  (<https://data.transportation.gov/Trucking-and-Motorcoaches/Company-Census-File/az4n-8mr2>)
- License: U.S. Government work (17 U.S.C. 105). The view metadata
  (<https://data.transportation.gov/api/views/az4n-8mr2.json>) has the Common
  Core block `"Rights": "public", "Publisher": "Federal Motor Carrier Safety
  Administration", "Bureau Code": "021:17"`, and the DOT DCAT catalog has
  `"accessLevel": "public"`. The view sets no `licenseId`, so the
  public-domain status rests on federal authorship. `download.sh` re-checks
  these fields on every run.
- Series: `mcs150_mileage_u32` (primary, native_numeric). `dot_number` is used
  only to order and page the query. It is never emitted. No names, phones,
  addresses or e-mails are requested.

## Scope (authoring probe, 2026-12-21, rowsUpdatedAt 2026-12-22T02:45:49Z)

`mcs150_mileage_year` is a free text field. Only the exact strings
`'2000'`..`'2025'` are kept, using server-side string equality. Census-wide
group counts:

| group | rows |
|---|---|
| kept 2000-2025 | 2,244,136 |
| null year | 192,326 |
| `'0'` | 1,990,546 |
| pre-2000 years (1994-1999 ...) | 18,791 |
| 2026 (in progress) | 95,094 |
| other malformed (`'1'`, `'1000'`, `'5000'`, `'201'`, `'9999'`, ...) | 6,102 |
| total census rows | 4,546,995 |

Per-year sizes grow strongly toward recent filings: 2000 19,399; 2001
22,774; 2002-2009 37k-42k; 2010-2019 41k-77k; 2020 106,569; 2021 144,751;
2022 166,664; 2023 211,740; 2024 370,986; 2025 323,444. The smallest year,
2000, has 3,698 distinct values (probed years 2005-2025: 6.8k-89k). The expected output is about 2.24 M values and
9.0 MB. The fetch is about 60 CSV pages, around 38 MB in total. Pre-2000
years are dropped because they are thin (1999 has 7,091 rows), and 2026
because it is still in progress.

Value structure: in 2000-2011 the most common value is the round 10,000-mile
declaration (10.8-15.5% of a year; 1-mile filings are under 1% before 2010).
From 2012 on the 1-mile placeholder filing is the mode, from 14.5% (2012) up
to 36.8% in 2020 (39,244 of 106,569), falling to 12.1% in 2025. Values 1 and
10000 together never exceed 43% of a year.
Round declarations (5,000, 10,000, 20,000, 50,000, 100,000) are mixed with
exact odometer totals. About 48,000 values are at least 10^6, and about 500
are at least 10^8.

## Realized build (driver download 2026-12-21, rowsUpdatedAt 1797907549)

The download snapshot was the same census state as the authoring probe
(rowsUpdatedAt unchanged at start and end of the run; every year's fetched rows
equal its server count(*) and census-wide group count). Output: 26 samples,
2,244,123 uint32 values, 8,976,492 bytes (2,244,136 rows minus 1 empty cell
and 12 values >= 2^32). Per year: 19,399 values (2000, 3,698 distinct) to
370,983 values (2024, 74,148 distinct); zeros 9-1,219 per year; largest mode
share 36.8% (value 1, 2020).

## Missing / out-of-range policy (same in build and verify)

- empty `mcs150_mileage`: skipped and counted as `null_skipped` (1 cell, in
  2023)
- non-digit cell: skipped and counted as `malformed_skipped` (0 at authoring
  time; more than 100 in a year is fatal)
- value >= 2^32: skipped and counted as `over_u32_skipped`. There are 12
  such cells in total, from 4.34e9 to 9.54e9 miles, which no carrier can
  physically drive. More than 0.1% of a year is fatal. They are dropped
  rather than widening the family to u64.
- `0` (9-1,219 per year) and `1` are kept as filed. The index records
  `zero_count` and `one_count` per year.

## Live census

The census is refreshed daily, so no checksum can be pinned in advance.
`download.sh`:

1. checks the view metadata and records `rowsUpdatedAt`;
2. for each year, takes the server `count(*)` and `count(mcs150_mileage)`
   for `$where=mcs150_mileage_year='YYYY'`. It then keyset-pages
   `$select=dot_number,mcs150_mileage`, `$order=dot_number`,
   `dot_number > <last>`, `$limit=50000` (never `$offset`), validating each
   page (exact header, two fields, dot_number strictly increasing integers).
   Finally it re-takes the counts. The fetched rows and non-empty counts must
   equal both counts, or the year is refetched (up to 3 attempts);
3. after all years, fetches the census-wide `$group=mcs150_mileage_year`
   table. Every year's fetched row count must equal its group count from
   that same run. Years that disagree are refetched (up to 3 passes);
4. writes `downloads/<id>/<year>/year_summary.json`, `fetch_summary.tsv` and
   `year_groups.tsv` (which also logs the excluded groups).

`build.sh` and `verify.sh` check the pages against the recorded sha256
values and counts, not against hard-coded upstream numbers. A rerun on
another day produces slightly different counts. In that case
`manifest.toml` `total_size_bytes` has to be updated to the realized output,
because verify enforces it.

## Conversion

- `build.sh` runs `scripts/fmcsa.py build`. It reads the pages with
  `csv.reader`, applies the policy above, and packs `int(value)` as
  little-endian uint32. Output goes to
  `samples/<id>/mcs150_mileage_u32/YYYY.bin`, the index to
  `index/<id>/samples.jsonl` (with per-year counters, min/max, distinct,
  mode, sha256 and snapshot time), and the ingest counts plus group table to
  `filtered/<id>/ingest_stats.json`.
- `verify.sh` runs `scripts/fmcsa.py verify`. It re-derives every sample with
  an independent byte-level regex parser (no csv module) and compares bytes
  and sha256. It checks row and non-empty counts against the recorded server
  and group counts, and recomputes min/max, distinct, mode and zero/one
  counts from the stored values. It rejects years with fewer than 10,000
  values, fewer than 1,000 distinct values, or one value filling 50% or
  more. It also checks the manifest `sample_count` and `total_size_bytes`.

## Novelty

`novelty.py --terms fmcsa mcs150 "carrier census" az4n-8mr2` finds no
match in local recipes, the registry or the downstream corpus. The same
portal only contributes ITS DataHub u16/f64 families (BSM, SPaT, loop
detectors, NGSIM). The closest quantity in the corpus is per-vehicle odometer
mileage (DVSA MOT tests). Fleet-level annual VMT declared by companies is a
different generation process: it spans 9 orders of magnitude and has a
large placeholder spike at 1 and round-number declaration spikes. It is
still a heavy-tailed self-reported u32 administrative column, a crowded
regime, so the Strict v2 gate decides.
