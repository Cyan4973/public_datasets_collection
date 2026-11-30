# EBI eQTL Catalogue r7 · GTEx v8 gene-expression nominal cis-eQTL p-values · chr21 · float64

One sample per GTEx v8 tissue (49 tissues): the `pvalue` of every distinct
tested (gene, variant) pair on chromosome 21 in the eQTL Catalogue all-pairs
nominal summary statistics table `QTDxxxxxx.all.tsv.gz`, as little-endian
IEEE-754 float64, in file order (position, then gene).

## rsID duplicate rows

The all-pairs table repeats a (molecular_trait_id, variant) test once per
dbSNP rsID mapped to the variant (e.g. ENSG00000275464 / chr21_5240735_G_GA
with rs1444692629 and rs201306012). The copies sit next to each other and are
identical in columns 1–18; only column 19 `rsid` differs. Only the first copy
is emitted, so each test contributes one p-value. A repeated key whose columns
1–18 differ is fatal. Order: structural row checks → duplicate removal → NA
check. Realized: 3,402,539 of 100,035,758 raw rows removed (3.40 %; 3.3–3.8 %
per tissue), per-sample count in the index field `rsid_duplicate_rows_skipped`.
Both build and verify check
`value_count == tbi_rows − rsid_duplicate_rows_skipped − na_pvalues_skipped`.

- Source: EBI eQTL Catalogue release 7, study QTS000015 (GTEx v8), uniformly
  re-processed with the eQTL Catalogue QTLtools pipeline (1 Mb cis window).
- Selection: `dataset_metadata_r7.tsv` rows with `study_label = GTEx` and
  `quant_method = ge` → exactly 49 datasets (QTD000116 … QTD000356, step 5),
  pinned with exact file sizes in `scripts/gtex_ge_datasets.tsv`. Exon,
  transcript, txrevise and leafcutter quantifications are excluded so that the
  family is one regime.
- License: CC-BY-4.0 for data ("All eQTL Catalogue code is distributed under
  Apache 2.0 license and all its data is distributed under Creative Commons
  Attribution 4.0 International License", https://www.ebi.ac.uk/eqtl/License/).
  `download.sh` re-checks this sentence.

## Why chromosome 21 and why a byte range

The full files are 2.6–4.0 GB each (168 GB total). Each file is tabix-indexed,
so the `.tbi` gives the exact BGZF virtual-offset range of chromosome 21
(about 1.3 % of the file). `download.sh` fetches the index, parses it,
and requests only `[start block, end block + 65535]`. The first and last
virtual offsets cut the range exactly at row boundaries: probing showed the
range starts mid-block right after the last chr20 row and ends right before
the first chr22 row. The pseudo-bin 37450 gives the exact chr21 row count,
which build and verify both check (QTD000116: 2,182,559 rows).

Realized download: 2.19 GB of chr21 ranges, 107 MB of tabix indexes,
3 MB of header blocks.

## Pipeline

- `download.sh`: license check → metadata selection check → per dataset: `.tbi`
  (exact pinned size) → `eqtl_chr21.py tbi-range` (checks tabix preset
  col_seq=2/col_beg=3, meta `#`, pseudo-bin agreement, no overlap with other
  contigs) → header block (bytes 0–65535, 19-column header check) → chr21
  range by resumable `curl --range` in a loop (rejects a non-206 reply or a
  Content-Range total that differs from the pinned file size;
  `--max-filesize` guards against a server ignoring Range) → BGZF structure
  check.
- `build.sh`: `eqtl_chr21.py build` inflates each range block by block
  (CRC32 and ISIZE checked), slices it by virtual offsets, and keeps rows
  with 19 fields, chromosome `21` and non-decreasing position. It drops rsID
  duplicate rows (a per-position key → columns 1–18 map), then writes
  `pvalue` as `<d`. `NA` p-values are skipped and counted. It writes
  `index/<id>/samples.jsonl` and `filtered/<id>/build_stats.json`.
- `verify.sh`: re-decodes each range with a different path (per-member gzip
  framing plus offset arithmetic plus whole-text parsing, with duplicates
  detected by comparing each row with the previous one). It then
  compares bytes, the index fields, min/max taken from the stored float64,
  the duplicate and NA counts, the zero and below-float32 counts, the TBI row counts, the cap policy and the manifest totals,
  and rejects degenerate series.
- Size cap: 49 × ~2 M values × 8 B ≈ 0.77 GB is expected. If the total ever
  exceeded 1e9 B, whole tissues would be dropped largest-first; the build
  never truncates inside a tissue.

## Width

The source prints 6 significant digits, so most values would also fit in
float32. float64 is needed for the strong-association tail: p-values go
below 1.18e-38, the float32 minimum normal (realized: 15,402 of 96,633,219
values, 0.016 %, in 40 of 49 tissues; global minimum 1.42329e-173), where
float32 is subnormal or zero.
`build_stats.json` reports the exact count (`pvalues_below_float32_min_normal`).

## Caveats

- The 49 tissues differ in donor count (73–702), which changes how deep the
  small-p tail goes, but not the unit, the test or the text precision.
- Realized build: 49 samples, 96,633,219 values, 773,065,752 bytes
  (1.35–2.87 M values per tissue, median 1.97 M) from 100,035,758 raw rows
  minus 3,402,539 rsID duplicates, 0 NA p-values, 0 exact zeros,
  15,402 values below the float32 minimum normal, global range
  [1.42329e-173, 1.0]. Download: 2,190,719,153 B of chr21 ranges +
  107,467,627 B of tabix indexes + 3,211,264 B of header blocks.
