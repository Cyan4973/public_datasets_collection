# RDW Gekentekende Voertuigen: passenger-car catalog list price (EUR), uint32

One little-endian uint32 sample per first-admission calendar year, 2005-2025
(21 samples). Each sample holds the `catalogusprijs` of every registered
passenger car (`voertuigsoort = 'Personenauto'`) whose
`datum_eerste_toelating` falls in that year, in registration-key (`kenteken`)
order. `catalogusprijs` is the manufacturer list price in whole euros,
including VAT and BPM, as recorded in the Dutch national vehicle register.

- Source: RDW Open Data, Socrata view `m9d7-ebf2`
  (<https://opendata.rdw.nl/Voertuigen/Open-Data-RDW-Gekentekende_voertuigen/m9d7-ebf2>)
- License: Public Domain. The view metadata
  (<https://opendata.rdw.nl/api/views/m9d7-ebf2.json>) has
  `"license": {"name": "Public Domain"}, "licenseId": "PUBLIC_DOMAIN"` and
  attribution "Team Open Data RDW". `download.sh` checks this on every run.
- Series: `catalogusprijs_eur_u32` (primary, native_numeric). `kenteken` is
  used only to order and page the query. It is never emitted.

## Scope and expected size (authoring probe, 2026-12-21)

| years | cars per year | with catalog price |
|---|---|---|
| 2005-2009 | 205k-352k | 83k-228k (40-65%) |
| 2010-2025 | 430k-573k | 98-99.9% |

That is about 8.57 M values and 34.3 MB of output, from about 9.3 M fetched
rows (~140 MB of CSV pages). 2026 is excluded because it is a partial year.
Years before 2005 are excluded because under 1% of cars have a price
(2004: 1,031 of 172,598).

The value range at authoring time was 1 to 9,689,076 EUR. Implausible
register values (1, 40, 55 EUR, and multi-million entries) are kept as-is,
with no clipping. Per-year min/max are in the sample index.

## Realized build (2026-12-21)

The driver's download fetched 198 pages (153,224,919 bytes of CSV) in about
570 s. All 21 years were fetched against the same snapshot
(`rowsUpdatedAt` 1797839681). The build produced 21 samples, 8,571,048
values and 34,284,192 bytes, which equals the authoring-time server counts.
Per-year minimum values were 1-1,822 EUR and maximum values were
589,412-9,689,076 EUR. No duplicate kenteken were found.

## Live register

The register is updated daily, so no checksum can be pinned in advance.
For each year `download.sh`:

1. records the view's `rowsUpdatedAt` and the server `count(*)` and
   `count(catalogusprijs)` for the year's `$where`;
2. keyset-pages `$select=kenteken,catalogusprijs`, `$order=kenteken`,
   `kenteken > '<last>'`, `$limit=50000` (never `$offset`), validating each
   page: exact header, two fields, kenteken strictly increasing, integer
   prices below 2^32;
3. re-takes the counts afterwards. The fetched rows and non-empty prices must
   equal the counts both before and after, or the year is refetched
   (3 attempts at most);
4. writes `downloads/<id>/<year>/year_summary.json` (fetch time,
   rowsUpdatedAt, counts, per-page size and sha256) and an overall
   `downloads/<id>/fetch_summary.tsv`.

`build.sh` and `verify.sh` check the pages against those recorded sha256
values and counts, not against hard-coded upstream numbers. A rerun on
another day produces slightly different counts. In that case
`manifest.toml` `total_size_bytes` has to be updated to the realized output,
because verify enforces it.

## Conversion

- `build.sh` runs `scripts/rdw.py build`. It reads the pages with
  `csv.reader`, dedupes on kenteken (a repeated key with a different price is
  fatal), skips empty `catalogusprijs` cells (counted as `null_skipped`), and
  packs `int(value)` as little-endian uint32. Output goes to
  `samples/<id>/catalogusprijs_eur_u32/YYYY.bin`, the index to
  `index/<id>/samples.jsonl`, and the ingest counts to
  `filtered/<id>/ingest_stats.json`.
- `verify.sh` runs `scripts/rdw.py verify`. It re-derives every sample with an
  independent byte-level regex parser (no csv module) and compares bytes and
  sha256. It checks rows, values and nulls against the recorded server counts
  and recomputes min/max and distinct counts from the stored values. It
  rejects samples with fewer than 10,000 values, fewer than 1,000 distinct
  values, or one value filling 50% or more, and it checks the manifest
  `sample_count` and `total_size_bytes`.

## Notes and caveats

- Homogeneity: one vehicle class, one register field, one unit (whole EUR).
  2005-2009 samples cover only the cars that have a catalog price recorded
  (40-65%). The quantity and unit are the same, but the population is a
  register-dependent subset. Within a year, the populated rows cluster in
  particular kenteken series.
- Ordering: kenteken order roughly follows issue order within each plate
  series (sidecode), so neighbouring values are cars registered close
  together in time. Within each year it is the register's natural key order.
- Strict v2 self-check at authoring time (2023 slice, 495,124 values) against
  the 32-bit library: the nearest family is
  fiskeridir_landing_notes_product_weight_10g_u32 (fdist 0.284), and
  hmlr_ppd_residential_sale_price_gbp_u32 is at fdist 0.399. Not a clone.
  best_bf 2.08, production gap -17.3%.
