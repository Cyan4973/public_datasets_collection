# cms_physician_provider_service_avg_submitted_charge_f64

CMS publishes **Medicare Physician & Other Practitioners - by Provider and
Service** once a year. The table has one row per rendering provider (NPI), HCPCS
service code and place of service (facility `F` or office `O`), summarizing
Medicare Part B fee-for-service claims for the data year. CMS drops rows with
fewer than 11 beneficiaries. This recipe emits a single column,
`Avg_Sbmtd_Chrg`: the provider's average **submitted (billed) charge** per
service in USD, i.e. total submitted charges / `Tot_Srvcs`.

- **One sample per data year**, DY2013 to DY2024 (12 samples).
- **Bounded subset: the leading 1,000,000 rows of each year, in published
  order.** The tables have 9.29M-10.14M rows. The published order is ascending
  by (NPI, HCPCS, POS), so the subset is the block of providers with the lowest
  NPIs (1003000126 up to about 1104xxxxxx). **It is not a random draw.** The
  NPI is an "intelligence-free" identifier: the number carries no information
  about specialty or location. Even so, the block is a contiguous NPI range
  and not a designed sample.
- Values are stored as **little-endian IEEE-754 float64**: 12 x 1,000,000
  values = 96,000,000 bytes.
- Realized statistics (12 x 1M values): 58.1-61.4% of values per year are
  whole-dollar chargemaster prices (125, 150, 233). 35.7-39.0% are rational
  averages printed to 11 significant digits (`147.06306306`, `1086.9230769`)
  that float32 cannot hold exactly. There are 288k-318k distinct values per
  year. Values range from $0.00005 to $99,999.99. At most 3 values per year
  are $99,999 or more (DY2020 onward), and 1.1k-2.5k per year are under $1.
  The most frequent value (e.g. 150.0 or 40.0) fills 0.86-1.29% of a year.
  In the probes, zlib-9 gave about 2.2x and xz about 2.8x.

## Source and license

- Catalog: `https://data.cms.gov/data.json` (DCAT-US, catalog
  `accessRights: public`). Each pinned dataset is titled `Medicare Physician &
  Other Practitioners - by Provider and Service : <year>`. Every distribution
  of every pinned dataset declares
  `"license": "https://www.usa.gov/government-works"`. Each dataset also has
  `accessLevel: public` and publisher *Office of Enterprise Data and Analytics
  (OEDA)*, part of CMS. These are US federal government works with no
  copyright (17 U.S.C. 105). `download.sh` re-checks all of this on every run
  and saves the extracted records to `downloads/<id>/catalog_evidence.json`.
- Data: the data-api v1 endpoint of each data-year dataset.
  `scripts/years.tsv` pins the UUIDs, full-table `found_rows`, CSV URLs and
  CSV sizes. CMS re-releases files: DY2013-2022 CSVs are under `2025-11/`,
  DY2023 under `2025-04/`, and DY2024 (`PHY_R26_P05_V10_D24`) under
  `2026-05/`.
- DY2024 has two API distributions in the catalog: `92396110-...` (the
  dataset identifier) and `335e5f35-...`. Both report 9,781,673 rows, and
  their pages at offset 995000 are byte-identical. The recipe pins the dataset
  identifier.

## Why the API, and why these projected columns

The 12 official CSVs total about 36.7 GB (28 columns, including provider
names and addresses). The API supports column projection, so each year is
paged as
`?size=5000&offset=k*5000&column=Rndrng_NPI,HCPCS_Cd,Place_Of_Srvc,Avg_Sbmtd_Chrg`
for k = 0..199. That is 2,400 pages and about 1.12 GB on disk (about 93
bytes per row); curl `--compressed` shrinks the transfer. A page takes about
1.7 s.

The screener suggested projecting only `Avg_Sbmtd_Chrg` and `Rndrng_NPI`.
The recipe also projects `HCPCS_Cd` and `Place_Of_Srvc` because (NPI, HCPCS,
POS) is the table's unique row key. Offset paging has no documented sort
guarantee. If the order were unstable, a provider's run of rows could be
duplicated or skipped across a page boundary, and NPI ordering alone cannot
detect that. With the full key, `download.sh` requires all 1,000,000 keys of
a year to be unique. This costs about 40% more download bytes, which is still
far below the cap. The key columns are used only for these checks and are
never emitted. They are not personal data (an NPI identifies a provider, and
HCPCS and POS are service codes).

## Published-order evidence

For each year, `download.sh` proves that the API rows equal the leading rows
of the official CSV:

1. **Head.** It fetches CSV bytes 0-131071. All complete rows there (about
   390-420) must equal the first API rows, compared as exact strings on the
   four fields.
2. **Cut.** It bisects the 3 GB CSV on NPI with about 12 probes of 16 KB
   each, to find where the NPI of the last kept row (row 999,999) sits. It
   then fetches a window of 7 MB or less around that point. The window must
   contain the last kept API row exactly once, preceded by at least 2,000
   contiguous rows identical to the API rows before it. In the production
   download, every year matched 393-418 head rows and 10,269-11,896
   contiguous rows ending at the anchor. That was the whole window part
   before the anchor, and in every year the next CSV row carried the same
   NPI as the anchor.

These raw CSV ranges contain provider names and addresses. `csv-extract`
reduces each one to the four key/value fields the moment it arrives, and the
raw bytes are deleted (also on abnormal exit, via a trap). Only
`csv_head.tsv`, `csv_anchor.tsv`, `csv_header.json` (column names) and
`csv_anchor.json` (byte offsets) are kept. `verify.sh` fails if a raw range
file is left behind.

## Pipeline

- `download.sh`:
  1. Validate the catalog: identity, temporal year, accessLevel, license and
     API accessURL for each pinned UUID.
  2. For each year, require that `/data/stats` returns the pinned
     `found_rows`. A re-release aborts with a "re-pin" message.
  3. Fetch the 200 pages into `api/dy<YYYY>/p<offset>.json`. A page is kept
     only after `physvc.py validate-page` passes. It must hold exactly 5,000
     records with exactly the four fields, a 10-digit NPI, a `[0-9A-Z]{5}`
     HCPCS code, POS in {F, O}, and `Avg_Sbmtd_Chrg` as a plain decimal that
     parses to a positive finite float. NPI must be non-decreasing. Each page
     gets up to 3 attempts, then the run aborts. A re-run resumes at the first
     missing page.
  4. Fetch the CSV head and run the bisection and window step described above.
     Every range must report the pinned Content-Range total and have its exact
     length.
  5. Run `physvc.py validate-year`. It checks the row count, NPI order across
     pages, key uniqueness, the head match and the anchor match, and logs the
     number of strict key-order breaks (0 in all 12 production years).
- `build.sh` (`physvc.py build`) re-parses the pages with `json.loads` and
  re-applies the value and order checks. It writes
  `samples/<id>/avg_sbmtd_chrg_f64/dy<YYYY>_avg_sbmtd_chrg.bin` with
  `struct.pack('<d')`. Each index row records the data year, UUID, row range,
  table size, first and last NPI, min and max (from the stored float64),
  distinct count, whole-dollar count, float32-exact count and sha256.
- `verify.sh` (`verify_physvc.py`) uses an independent regex parser that must
  rebuild each raw page byte-for-byte. It converts values through
  `decimal.Decimal`, re-checks key uniqueness and NPI order, and re-derives
  and compares each sample byte-exactly. It also re-checks the CSV evidence
  extracts, the index fields and the manifest `sample_count` and
  `total_size_bytes`. A year fails if it has fewer than 1,000 distinct values,
  one value filling 5% or more, a non-positive minimum, or fewer than 10% of
  values that need float64.

## Missing values

None are tolerated. `Avg_Sbmtd_Chrg` is never blank at the row level, because
CMS suppresses by dropping rows, not cells. A blank, non-decimal, non-finite
or non-positive value, a short page, a duplicate key or an NPI order break is
fatal in download, build and verify alike.

## Scope and homogeneity choices

- One quantity (average billed charge per service, USD), one publisher
  pipeline (CMS OEDA Part B NCH claims summary) and one printing convention
  (11 significant digits) in every year. Probes of DY2013, 2016, 2020 and
  2024 show the same value mix.
- Excluded on purpose:
  - `Avg_Mdcr_Alowd_Amt`: fee-schedule driven, and noisy at zlib 1.32x.
  - `Avg_Mdcr_Pymt_Amt` and `Avg_Mdcr_Stdzd_Amt`: deterministic transforms of
    the allowed amount.
  - The integer counts `Tot_Benes`, `Tot_Srvcs` and `Tot_Bene_Day_Srvcs`.
  - The *by Provider* and *by Geography and Service* tables: different
    aggregation levels.
- Strict v2 (`tools/autocollect/strict_v2.py gate`) on the realized 12 x 1M
  output returned `OK`, with no redundant series and no sibling clones.
  best_bf was 2.45 (top op `zl.tokenize_numeric_sorted`), with a production
  gap of -4.34%. The nearest family is
  `gigadb_cort_liver_imrt_beamlet_dose_influence_f64` at fdist 0.149. That is
  just under the 0.15 feature threshold, but its d_bf is 0.34 against a 0.05
  limit, so it is not a clone. The next nearest are the GTEx chr21 eQTL
  p-values (fdist 0.21) and `pubchem_monoisotopic_mass_da_f64` (fdist 0.24).
  An earlier probe run (4 x 100k values) also returned `OK`.

## Privacy

The source rows identify rendering providers (public NPPES identities), not
patients. The API download holds only NPI, HCPCS, POS and the charge. The CSV
evidence keeps only the same four fields. The emitted samples hold only dollar
amounts.
