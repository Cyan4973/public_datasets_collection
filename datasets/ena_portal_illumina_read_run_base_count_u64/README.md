# ENA Illumina read runs: per-run sequencing base yield (`base_count`), uint64

This recipe collects the output yield of public Illumina sequencing runs:
`base_count` is the total number of bases one run delivered, as deposited in
the European Nucleotide Archive (ENA). The values come from the ENA Portal API
`read_run` result, restricted to `instrument_platform="ILLUMINA"`.

There is one sample per `first_public` calendar month. The months are the
first month of each quarter, 2014-01 to 2026-10 (52 months, listed in
`months.tsv`). Each sample holds the `base_count` of every Illumina run first
made public in that month, in natural `run_accession` order, stored as
little-endian uint64.

## What the quantity is

`base_count` is the instrument's output measure. It counts the nucleotide
calls of one sequencing-by-synthesis run (MiSeq, MiniSeq, NextSeq, HiSeq,
NovaSeq, ...). For untrimmed fixed-cycle runs it equals
`read_count x bases per spot`, for example 2x150 = 300 or 2x151 = 302. About
half the runs carry that reads x cycles lattice; trimmed or variable-length
runs break it. Values span about 1e5 to 1e12 bases, and about 12% exceed 2^32,
so 64 bits is the native width, not a widened mirror.

The sibling columns of the same table (`read_count`, read lengths, dates,
`instrument_model`) are deliberately not collected. The primary payload is
`base_count` only. `run_accession` is fetched only so the rows can be put in a
deterministic order; it is not stored.

## Source and license

- API: `https://www.ebi.ac.uk/ena/portal/api/` (`count` and `search`
  endpoints). Anonymous GET, no API key.
- License: INSDC open data policy, <https://www.insdc.org/policy>: "no use
  restrictions or licensing requirements will be included in any sequence data
  records, and no restrictions or licensing fees will be placed on the
  redistribution or use of the database by any party." The accepted
  `ena_prjeb2065_454_sff_flowgrams_u16` recipe uses the same basis.

## Scope (authoring probe, 2026-12-25)

The count endpoint returned 13,653,205 Illumina runs over the 52 months, of
which 616,547 (4.5%) have `base_count = 0`. Monthly counts range from 17,891
(2015-01) to 1,011,026 (2023-07). The zero share is highest early on: 42% in
2014-07, 34% in 2014-01, 31% in 2016-01. From 2017 it is usually under 10%
(the exceptions are 2023-07 and 2025-04, at about 8% and 19%). The expected
primary output is about 13.65M values, roughly 109 MB. The expected download
is about 320 MB of TSV.

## Reproducibility and drift

The `read_run` table is live. Runs become public late (backdated
`first_public`) or get suppressed, so **a re-download may differ** from the
pinned counts and checksums. The recipe handles this as follows:

1. For each month, `download.sh` fetches and stores the count response
   first (`count_<YYYY-MM>.txt`). It then fetches the search TSV with
   `limit=0`.
2. The TSV must have the exact header `run_accession<TAB>base_count`, a
   valid accession on every row, digit-only `base_count` values below 2^64 (or the literal sentinel `-1`),
   unique accessions, and exactly as many rows as the count.
3. If the check fails, or curl fails, the month is retried once. If the
   retry also fails, the month is fetched as two half-months (days 1-15 and
   16-end), each with its own count check, and the halves are concatenated.
   If that fails too, the script stops.
4. A month whose row count differs from the 2026-12-25 probe (`months.tsv`
   `probe_count`) by more than 2x is fatal, because that means the query
   semantics changed. Smaller differences are logged as drift.
5. `downloads/<id>/download_inventory.tsv` records, for every month, the
   fetch mode, the count response, the row count and the SHA-256 of the raw
   TSV. The realized values are copied below after the build. The raw-TSV
   SHA-256 also depends on the API's unspecified row order. The per-sample
   SHA-256 in the index does not, because rows are sorted.

Realized download (driver run 2026-12-25; build/verify 2026-12-29): all 52
months were fetched in `full` mode (no half-month fallback). Each month's TSV
row count equalled both its count response and the 2026-12-25 probe count
exactly, 13,653,205 rows in total, 288.6 MB on disk. Per-month raw-TSV
SHA-256 values are in `downloads/<id>/download_inventory.tsv`. Per-sample
SHA-256 values (order-independent, because rows are sorted) are in
`index/<id>/samples.jsonl`, with `filtered/<id>/build_stats.json` alongside.

Realized output: 52 samples, 13,653,141 uint64 values, 109,225,128 bytes.
64 rows (0.0005%) were dropped as the `-1` sentinel, in 19 months, at most 15
per month (2018-04 and 2019-07). No row had an empty value. Zeros are 616,547
values (4.52%), and the per-month zero share ranges from 0.26% (2025-10) to 41.8% (2014-07). 11.9%
of values are at least 2^32. The largest value is 1,609,240,425,502
(2025-04). Samples range from 17,891 values (2015-01) to 1,011,026 values
(2023-07). The median is about 219k values per sample.

## Conversion

- Missing values: rows with an empty `base_count` are dropped, and the number
  dropped is recorded in the index. The literal value `-1` is ENA's "not
  computed" sentinel (`read_count` is `-1` on the same rows). On 2026-12-25 it
  was the only negative value in the API (`base_count<0` and `base_count=-1`
  both count 359 Illumina runs, `base_count<-1` counts 0; 2 of them fall in
  2017-01). Those rows are dropped as missing and counted as
  `dropped_sentinel`. `verify.sh` fails if they exceed 1% of a month. Any other
  negative or non-digit value is fatal. Zeros are kept verbatim, since 0 is ENA's
  stored value, mostly for runs whose statistics were never computed. The
  share of zeros per month is reported, and no single value may fill 80% or
  more of a sample.
- Order: rows are sorted by (accession prefix `DRR`/`ERR`/`SRR`, integer
  serial), because the API order is unspecified.
- Packing: `struct.pack('<Q', ...)`, one file per month at
  `samples/<id>/base_count_u64/illumina_read_runs_first_public_<YYYY-MM>.bin`.
- Index: `index/<id>/samples.jsonl` holds the required fields plus `min_value`
  and `max_value` computed from the stored uint64 values, `zero_count`,
  `values_ge_2_32`, `distinct_values`, `top_value_fraction`, `source_rows`,
  `dropped_empty`, `dropped_sentinel` and `sha256`.

`verify.sh` re-parses every TSV with an independent csv-based reader and
re-packs with `array('Q')`. It requires byte equality with each sample, and
checks the index statistics, the degeneracy bounds and the manifest totals.

## Run

```bash
bash staging/ena_portal_illumina_read_run_base_count_u64/download.sh
bash staging/ena_portal_illumina_read_run_base_count_u64/build.sh
bash staging/ena_portal_illumina_read_run_base_count_u64/verify.sh
```

Logs are written to `.data/logs/ena_portal_illumina_read_run_base_count_u64/`.

## Notes

- Not catalog metadata: the payload is a measured instrument output (bases
  called per run), not an ID, a text length or an entity count.
- Platform mix inside Illumina (MiSeq at about 1e8-1e10 bases, NovaSeq at
  about 1e10-1e12) is the natural population of the quantity. Other
  platforms are excluded by the query.
- Unrelated, unregistered, gitignored old drafts `staging/ena_portal_search`
  and `staging/ena_runs_portal` exist. They are not reused.
