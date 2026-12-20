# CMS Medicaid NADAC per-unit drug acquisition cost float64 development

## Outcome

Accepted `medicaid_nadac_weekly_drug_unit_cost_f64`. It is the National Average Drug Acquisition Cost per pricing unit (`nadac_per_unit`, USD per EA/ML/GM) that CMS publishes every week, stored as native little-endian IEEE-754 float64. There is one sample per calendar month: the earliest weekly release (`As of Date`) of each month from January 2022 to December 2026.

This is the corpus's first pharmaceutical reference-price family. The nearest price families (EIA petroleum, NYC taxi fares, HMDA closing costs, WA FuelWatch, HMLR sale prices) are different quantities, produced by different processes and on different lattices. Strict v2 measured the series as OK: the nearest family is `tr_ood:ucerf3_fm31_branch_rupture_rate_f64` at fdist 0.371, d_bf 0.27 and c_top3 0.29, so it is not a clone.

## Source and rights

- Source: data.medicaid.gov NADAC annual weekly-reference CSVs on download.medicaid.gov, pinned by URL, size, MD5 (the CDN ETag) and SHA-256:
  - 2022 `nadac-national-average-drug-acquisition-cost-2022.csv`: 113,687,401 B, sha256 `937d305d…3a9`
  - 2023 `…-12-27-2023.csv`: 118,878,275 B, sha256 `9b39412e…cc`
  - 2024 `…-12-25-2024.csv`: 129,680,716 B, sha256 `f9ed76c6…491`
  - 2025 `…-12-31-2025.csv`: 139,475,442 B, sha256 `317c0387…ed80`
  - 2026 `…-12-16-2026.csv` (date-stamped weekly snapshot): 130,862,887 B, sha256 `9e7657d0…b9f`
- Total download: 632,584,721 bytes, plus the ~1.2 MB DCAT metastore, which is used only for license and identity checks.
- License: each annual DCAT record (dfa2ab14, 4a00010a, 99315a95, f38d0706, fbb83258) declares `"accessLevel": "public"` and `"license": "http(s)://www.usa.gov/publicdomain/label/1.0/"`, published by data.medicaid.gov (CMS, a US federal agency). Each record's `downloadURL` equals the pinned URL. download.sh re-checks this on every run.
- Safety: rows are drug products (NDC codes and descriptions). There is no personal, patient or pharmacy-identifying data.

## Shape and conversion

- Natural record: one weekly NADAC release, meaning all rows of an annual CSV that share one `As of Date`, kept in source row order (sorted by NDC description).
- Selection: the earliest release of each calendar month. Keyed by NDC, consecutive weekly releases are 99.9% identical, while first-of-month releases change 87-97% of prices. Monthly spacing therefore gives distinct samples rather than near-duplicates.
- Scope: 2022-2026 only. Those files are ordered by NDC description, so equal group prices form runs (about 78-80% of rows repeat the previous value). The 2013-2021 files are unordered (0% repeat the previous value), which is a different compression regime, and are excluded rather than re-sorted.
- Conversion: columns are located by normalized header (`NADAC_Per_Unit` vs `NADAC Per Unit`). Dates in MM/DD/YYYY or ISO form are parsed, and rows are grouped by date in stable order, which undoes the 2022-02-09 block spliced into the 2022 file. Each DECIMAL(10,5) string is parsed with a correctly rounded `float()` to binary64. Width: the schema maximum (9,999,999,999 in 1e-5 units) exceeds u32, and only 0.0-0.1% of values are exactly representable in float32, so float64 is the native decode.
- Excluded: NDC, description, dates, pricing unit, flags, explanation codes and `corresponding_generic_drug_nadac_per_unit`. Samples are not split by pricing unit, since it is one published field on one lattice.
- Missing values: a blank, non-decimal or non-finite price drops the row (counted per release). The build fails above 0.5% drops, if a release has fewer than 20,000 rows, or if fewer than 99% of adjacent rows are in description order. Realized drops: 0.

## Accepted output

- Releases seen: 259 (52/52/52/53/50 for 2022-2026)
- Primary samples: 60 (one per month, 2022-01-05 to 2026-12-02)
- Primary values: 1,690,451
- Primary bytes: 13,523,608
- Values per sample: minimum 24,893, median 29,161, maximum 30,574
- Distinct values: 3,936-5,497 per sample, 145,418 across all samples
- Value range: 0.00128 to 29,874.448 USD per unit, all on the 1e-5 lattice
- Compression, one sample: zlib -9 5.3-6.0x, xz 7.1-7.9x
- Aggregate SHA-256 of the per-sample digests: `5c33f6d3a52d63132b93bf7a22dc60cbe4aab152aa467ee19de6d557e3a48e21`

## Judge checks

- `gate.py staging/medicaid_nadac_weekly_drug_unit_cost_f64`: PASS, no warnings.
- `verify.sh`, run myself: `verify ok samples=60 values=1690451 bytes=13523608 distinct_values_all=145418`. It does an independent DictReader pass, an exact byte comparison, sha256 and stored min/max checks, and checks the manifest totals.
- download.latest.log: all five files show `integrity_ok` (size, MD5 and SHA-256 matched) and `validate bad_rows=0`. The metastore check reports a public-domain license for every year.
- Bytes: decoded 11 samples with `struct`. All values are finite, positive and on the 5-decimal lattice. Quantiles are plausible (median ~0.2 USD/unit, p99 91-304, max ~24-30k for STELARA-class biologics). No fill (mode 0.29%), and runs come from shared group prices.
- Redundancy between samples: CSV-level NDC-keyed comparison. 2022-02-02→02-09 has 99.9% of prices unchanged. 2022-01→02, 2022-02→03, 2024-04→05 and 2024-05→06 have only 10.4%, 12.9%, 4.7% and 2.8% unchanged.
- No duplicate NDCs within a release. 2022-02-02 has 52 order breaks, caused by CMS's punctuation-insensitive collation (it is source order). The 2024-05 jump (+1,930 rows, more brand/ML items) is NDC population growth within the same survey.
- Scope evidence: a 256 KB range probe of the 2021 file shows 0.000 equal-to-previous and 0.512 in description order (unordered), which confirms the 2022-2026 restriction.
- Rights: read the five DCAT records from the fetched metastore myself (license, accessLevel, and downloadURL equal to the pinned URL).
- Novelty: `novelty.py --terms` and `--type/--instrument/--archive` found no prior family. `--url` crashes (urllib IPv6 parse bug), so I grepped datasets/ and the downstream `transformer/source_data/le-u64` manually and found no medicaid, NADAC or drug-price family.
- Caveats noted, not blocking: the 2026 file is a date-stamped 12-16-2026 snapshot (December is still selected from 2026-12-02, so later snapshots would not change the selection). The download is ~47x the output, but the output is record-level values and the source files are pinned.
