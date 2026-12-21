# cms_partd_prescriber_total_day_supply_u32

CMS publishes **Medicare Part D Prescribers - by Provider** once a year. The
table has one row per prescriber NPI with at least 11 Part D claims in the data
year and summarizes that prescriber's Part D Prescription Drug Event claims.
This recipe emits a single column, `Tot_Day_Suply`: the total days of drug
supply over all fills the prescriber wrote (originals plus refills), in
integer days.

- **One sample per data year**, DY2013 to DY2024 (12 samples, the full
  published population). All 12 years were re-released in August 2026 in the
  same v20 schema.
- Rows keep the **published file order**. The file is not sorted by NPI
  globally: it is NPI-ascending in long runs with a rotated start.
- Values are stored as **little-endian uint32**. The pinned row counts give
  14,636,994 values and 58,547,976 bytes.
- Realized values (full build): min 11 in every year, max 4,339,426 (DY2013)
  to 7,528,400 (DY2024), 208k-269k distinct values per year, 18.3-20.3% of
  values above 65,535 (so uint16 would be too narrow), and the most frequent
  value covers at most 0.11% of a year.

## Source and license

- Catalog: `https://data.cms.gov/data.json` (DCAT-US 3.0, catalog
  `accessRights: public`). For each pinned dataset
  `Medicare Part D Prescribers - by Provider : <year>-12-03`, every
  distribution declares `"license": "https://www.usa.gov/government-works"`.
  Each dataset also has `accessLevel: public` and publisher *Office of
  Enterprise Data and Analytics (OEDA)*, part of CMS. That makes these US
  federal government works with no copyright (17 U.S.C. 105).
  `download.sh` re-checks all of this on every run and saves the extracted
  records to `downloads/<id>/catalog_evidence.json`.
- Data: the data-api v1 endpoint of each data-year dataset. The UUIDs, pinned
  `found_rows`, CSV URLs and CSV sizes are in `scripts/years.tsv`.
- DY2024 has two API distributions in the catalog (`14d8e8a9-...`, the
  dataset identifier, and `2d38b6fd-...`). Both report 1,416,883 rows and the
  same first rows. The recipe uses the dataset identifier.

## Why the API and not the CSVs

The 12 official CSVs total 7.97 GB (84 columns, including names and
addresses). The API supports column projection, so the recipe pages
`?size=5000&offset=k*5000&column=Prscrbr_NPI,Tot_Day_Suply`: 2,933 pages and
about 760 MB on disk (curl `--compressed` shrinks the transfer about 8x). A
page request with `size=10000` returned only 6,500 rows, so the API has a
hidden per-request cap. The recipe therefore uses 5,000 rows per page and
requires every page to be exactly full.

**Why NPI is projected too.** The screener suggested projecting
`Tot_Day_Suply` alone, which would be about half the bytes. Offset paging has
no documented sort guarantee, though. Duplicated or skipped rows from an
unstable order would go undetected with only an anonymous value column. With
NPI, `download.sh` can require that every year's NPIs are unique, and that the
first and last ~110-240 API rows match the published CSV's head and tail byte
ranges exactly (NPI and value). NPI is used only for those checks. It is never
emitted, and no names or addresses are downloaded.

## Pipeline

- `download.sh` runs in this order:
  1. Validate the catalog (identity, temporal year, accessLevel and license
     for each pinned UUID).
  2. For each year, require that `/data/stats` returns the pinned
     `found_rows`.
  3. Fetch the pages into `api/dy<YYYY>/p<offset>.json`. A page is kept only
     after `partd.py validate-page` passes: exact expected row count, exactly
     the two fields, a 10-digit NPI, and `Tot_Day_Suply` a plain integer in
     11..2^32-1. Each page gets up to 3 attempts, then the run aborts. A re-run
     resumes at the first missing page.
  4. Require that a probe at `offset=found_rows` returns `[]`.
  5. Fetch the CSV's first and last 128 KB by byte range. The Content-Range
     total must equal the pinned size.
  6. Run `partd.py validate-year`: the row count, NPI uniqueness, and an exact
     match of the CSV head and tail against the API rows.
- `build.sh` (`partd.py build`): re-parses the pages with `json.loads`,
  re-applies the count and value checks, and writes
  `samples/<id>/tot_day_suply_u32/dy<YYYY>_tot_day_suply.bin` with
  `struct.pack('<I')`. The index row also records the data year, UUID, min,
  max, distinct count, count above 65,535 and sha256.
- `verify.sh` (`verify_partd.py`): an independent regex parser must rebuild
  each raw page byte-for-byte. It re-derives each sample, compares it
  byte-exactly, and re-checks the index fields and the manifest
  `sample_count`/`total_size_bytes`. A series fails if it has fewer than 1,000
  distinct values, if one value fills >= 5% of it, or if fewer than 1% of its
  values are above 65,535.

## Missing values

None are tolerated. Provider-level `Tot_Day_Suply` is never suppressed (the
CMS suppression flags apply only to the GE65_, Brnd_, Othr_ and similar
sub-totals). A blank or non-integer value, a value below 11 (impossible,
because rows need at least 11 claims of at least 1 day each), a short page or
a count mismatch is fatal in download, build and verify alike.

## Scope and homogeneity choices

- One quantity, one unit (days) and one generation process (CMS aggregation
  of PDE claims per prescriber NPI) in the same v20 schema for all years.
- Excluded on purpose:
  - `Tot_Clms`, `Tot_Benes`, `Tot_30day_Fills` (decimal) and `Tot_Drug_Cst`
    (cents): different quantities.
  - The suppressed sub-totals.
  - The *by Provider and Drug* table: a different aggregation level.
  - The *by Geography and Drug* table.
- If a Strict v2 gate reports a clone of another heavy-tailed administrative
  integer table, the answer is not to pad the recipe with other columns.

## Privacy

The source rows identify prescribers (public NPPES provider identities), not
patients. The download holds only NPI and the numeric column, and the
emitted samples hold only the integers.
