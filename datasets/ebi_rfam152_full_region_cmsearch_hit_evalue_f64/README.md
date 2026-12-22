# Rfam 15.2 full-region cmsearch hit E-values (float64)

This recipe collects the statistical significance of every genomic hit of
the large Rfam 15.2 RNA families. Rfam builds a covariance model (CM) for each
non-coding RNA family and searches it against Rfamseq with Infernal
`cmsearch`. Each accepted hit is listed in `Rfam.full_region.gz` together
with its bit score and its E-value. The E-value is the expected number of
chance hits scoring at least as well in a search of the whole Rfamseq
database.

One sample is one Rfam family: the `evalue_score` column of all rows of
that family, in published row order (sequence accession, then position),
stored as raw little-endian IEEE-754 float64. Only this column is emitted.
Within a family, `bit_score` is essentially a monotone function of the
E-value, through the family's calibrated exponential-tail parameters, so it
would be a sibling clone. It is not collected, not even as auxiliary.

## Source and licence

- Release directory: `http://ftp.ebi.ac.uk/pub/databases/Rfam/15.2/`
  (official EMBL-EBI release; http is tried first because the pipeline proxy
  intermittently refuses HTTPS CONNECT, and https is the fallback).
- `Rfam.full_region.gz`: 122,175,133 bytes, Last-Modified 2026-12-15. No
  checksum is published, so its SHA-256 is pinned in `download.sh` and in
  `manifest.toml` from the first validated download (`e398aa5d...45404fd`,
  2026-12-22).
- `database_files/family.txt.gz`: 406,386 bytes, SHA-256 pinned. Used only
  to cross-check that each family's count of `type=full` rows equals
  `num_full`.
- `COPYING`: 601 bytes, SHA-256 pinned. Quote: "Rfam is freely available
  under the Creative Commons Zero ("CC0") licence.
  (http://creativecommons.org/publicdomain/zero/1.0/)".

## Format facts established by probing

- The header is exactly `rfam_acc rfamseq_acc seq_start seq_end bit_score
  evalue_score cm_start cm_end truncated type` (tab-separated). In the
  database dump, `evalue_score` is a `varchar(15)`, so the decimal text is
  the canonical value. It is printed like `%.2g` (`1.1e-18`, `7e-26`,
  `2.5e+02`, `1.6`).
- Rows are blocks of one family each, in ascending accession order. The
  build fails if an `rfam_acc` appears again after another family's block.
- `type` is `full` or `seed`. `seed` rows are seed-alignment sequences that
  the same search found in Rfamseq. They sit among the `full` rows in
  accession order and carry E-values in the same format (e.g. RF00004 has
  71,512 `full` rows and 13 `seed` rows). **Policy: keep both types.** They
  are the same quantity from the same `cmsearch` run, and dropping them would
  punch holes in the published record. For every family, the count of
  `full` rows must equal `family.txt` `num_full`; this held for
  RF00001 to RF00004 in the probe.
- Values below the float32 normal range are common (for example 15 % of
  RF00003, minimum 2.3e-42). This is why float64 is the native width here.

## Size selection

Rfam 15.2 has 4,336 families, and most are tiny. The recipe keeps the
families with **at least 1,000 rows** in `Rfam.full_region.gz`, counting both
`full` and `seed` rows. The count is taken from the file itself, so the
selection is deterministic. It keeps 362 families holding 9,393,869 hits
(median 1,991 hits per family). Using `family.txt` `num_full` would give 361. The build
records any family that falls on different sides of the threshold under the
`num_full` count and under the row count (`selected_by_*` in
`ingest_stats.json`). This is a size selection made to meet the per-sample
floor, not a quality filter.

The tRNA family RF00005 alone has about 5.3 M rows (about 43 MB). It is one
natural record and is kept whole. `verify.sh` streams it.

## Missing values, extremes

There are no missing values. Unparsable, negative, NaN or infinite tokens,
malformed rows, unknown `type` or `truncated` codes, and decimal tokens that
underflow binary64 are fatal in both build and verify. Printed zeros,
subnormals and the smallest printed values are kept exactly as printed;
nothing is clamped or dropped. The build reports counts of printed zeros,
binary64 subnormals and values below the float32 normal minimum, plus the
global minimum positive and maximum tokens. It also reports per-family
minima for the long rRNA families (RF00177, RF02541, RF02543, RF01960,
RF00028). These figures are restated below after the build.

## Novelty

There is no Rfam or Infernal recipe in the corpus. The nearest families are
`pfam_profile_hmm_match_emissions_f32` (fitted HMM parameters, a different
quantity and width) and the GWAS/eQTL p-value families (p-values clustered
in (1e-3, 1) with different precision). Search-significance E-values with
2-significant-digit decimal mantissas spread over more than 40 decades are a
new numeric regime.

## Running

```bash
bash staging/ebi_rfam152_full_region_cmsearch_hit_evalue_f64/download.sh
bash staging/ebi_rfam152_full_region_cmsearch_hit_evalue_f64/build.sh
bash staging/ebi_rfam152_full_region_cmsearch_hit_evalue_f64/verify.sh
```

Outputs:

- samples: `.data/samples/<id>/<id>/<rfam_acc>.bin`
- index: `.data/index/<id>/samples.jsonl` (includes per-sample `min`/`max`
  from the stored float64, `sha256`, `full_rows`, `seed_rows`)
- statistics: `.data/filtered/<id>/ingest_stats.json`
- logs: `.data/logs/<id>/`

`verify.sh` re-derives every sample from the source with a separate
byte-level parser and checks it against the stored file by SHA-256. It also
checks stored min/max and finiteness, the selection rule in both directions,
the `num_full` cross-check, family contiguity, and the manifest totals.

## Realized output

From the build of the pinned file (SHA-256
`e398aa5dc45bc95c5bd8023a085278f1a0d1fc04649f95f1b3e891c1645404fd`):

- Source: 9,829,886 rows (9,823,267 `full` + 6,619 `seed`) across 4,203
  families. The `full` count equals `family.txt` `num_full` for every family,
  and the sum of `num_full` is 9,823,267. The other 133 families in
  `family.txt` have `num_full` 0 and no rows.
- Kept: **362 samples**, 9,393,869 float64 values, 75,150,952 bytes. The
  median is 1,991 values per sample. The largest sample is RF00005 (tRNA,
  5,335,982 values, 42.7 MB), followed by RF00001 (5S rRNA, 594,154 values).
- Threshold disagreement: only RF04451 is selected by the row count but would
  not be by `num_full`, because its seed rows push it over 1,000. No family
  is selected by `num_full` alone.
- Range of kept values: min 0.0, max 1000.0. The largest token in the whole
  file is 1.2e+04, in a family that is not kept. There are no NaN, inf,
  negative or binary64-subnormal values.
- **Printed zeros:** the file has 109,111 tokens that are exactly `0`, and
  108,717 of them are in kept families. Infernal prints `0` when an E-value
  underflows. The smallest positive token is `1e-296`. Zeros cluster in the
  long rRNA families, as a share of each family's rows:

  | family | rows | printed `0` | below f32 min normal | min positive | max |
  |---|---|---|---|---|---|
  | RF00177 (SSU bacterial) | 42,649 | 20,392 (47.8 %) | 9,909 | 1.4e-296 | 1.4e-07 |
  | RF02541 (LSU bacterial) | 51,964 | 21,743 (41.8 %) | 14,149 | 1.1e-296 | 3.4e-08 |
  | RF01960 (SSU eukaryotic) | 75,755 | 30,009 (39.6 %) | 26,972 | 1.4e-296 | 1.1e-06 |
  | RF02543 (LSU eukaryotic) | 107,470 | 36,051 (33.5 %) | 36,515 | 1e-296 | 4.6e-05 |
  | RF00028 (group I intron) | 5,602 | 0 | 0 | 1.6e-38 | 5.7e-06 |
  | RF00001 (5S rRNA) | 594,154 | 0 | 0 | 7.5e-23 | 1.6 |
  | RF00005 (tRNA) | 5,335,982 | 0 | 0 | 8.6e-13 | 3.4e+02 |

  RF02540 (16.5 %) and RF02542 (2.8 %) are the only other families with
  zeros. Zeros and tiny values are kept as printed. No sample is more than
  50 % zeros, and no sample is constant.
- Values below the float32 normal minimum: 175,918 kept, plus the zeros. This
  is why float64 is the width.
- Two-significant-digit decimal mantissas give low per-family cardinality.
  The fewest distinct values is 35, in RF01352 (1,277 values).
- Aggregate SHA-256 of all samples in index order:
  `3b88f901be26d4ab8539070d036b9cda4c76b30b4b1d61630e3e5586e6f6c287`.
- Build time is about 17 s, and verify about 15 s.
