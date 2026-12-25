# GDC TCGA miRNA-Seq hairpin reads-per-million float64 development

## Outcome

Accepted `gdc_tcga_mirnaseq_mirna_reads_per_million_f64`. It holds the published `reads_per_million_miRNA_mapped` column of every eligible NCI GDC open-access TCGA miRNA Expression Quantification file, one float64 vector per tumor aliquot.

This family is distinct from the accepted `gdc_tcga_star_gene_expression_tpm_f64` recipe:
- **STAR TPM:** bulk mRNA RNA-Seq, STAR - Counts, 60,660 GENCODE v36 genes, 4 decimals.
- **This recipe:** small-RNA miRNA-Seq, BCGSC miRNA Profiling (BWA-aln, miRBase v21), 1,881 hairpins, 6 decimals. The files, assay and pipeline are all different.

Both are per-million normalized sequencing expression from the same archive, so the novelty is labelled `new_content_same_modality`. Strict v2 measures the bytes as clearly distinct: verdict STRONG, production gap -17.6%.

## Source and rights

**Source.** NCI GDC REST API, open-access tier.
- The `/files` listing (`data_type = miRNA Expression Quantification`, `access = open`, `cases.project.program.name = TCGA`; Data Release 46.0) is pinned in `sources.tsv` (sha256 `d87a45f9b4faf18274b2bb125af8311bde6cbffeb50c547d902e34078d062009`) by GDC UUID, md5 and size.
- Files arrive as 99 batched `POST /data` tar.gz bundles, 81,602,450 bytes on disk. They hold 496,702,877 bytes of TSV and are read in memory, never extracted.

**Selection.**
- Kept: experimental strategy miRNA-Seq, workflow BCGSC miRNA Profiling, platform Illumina, name ending `*.mirbase21.mirnas.quantification.txt`.
- Each file must carry one case, one sample and one aliquot of the project's primary-tumor sample type (TCGA-LAML: Primary Blood Derived Cancer - Peripheral Blood). The lowest file_id is kept per case.
- The rule never looks at values. The counts reconcile: 11,441 listed − 351 platform-less − 8 `*.mirnaseq.*` − 1,108 non-primary − 95 replicate aliquots = 9,879.

**Rights.**
- GDC open data falls under the NIH Genomic Data Sharing Policy (https://gdc.cancer.gov/access-data/data-access-policies). Users must not attempt re-identification and must acknowledge the datasets and the repository.
- The page sets no redistribution restriction. This is not a Creative Commons grant (spdx NONE).
- It is the same basis as the accepted `gdc_somatic_mutations`, `gdc_tcga_ascat3_gene_level_copy_number_u8` and `gdc_tcga_star_gene_expression_tpm_f64` recipes.

## Shape and conversion

Each natural record is one GDC miRNA quantification TSV (one sequenced aliquot).
- **Required layout:** the exact 4-column header and exactly 1,881 rows in the pinned miRBase v21 hairpin order (sha256 `286797685a97…ceb932ea34`, `hsa-let-7a-1` … `hsa-mir-99b`).
- **Conversion:** column 3 (`reads_per_million_miRNA_mapped`, a 6-decimal token) is parsed with `float()` and written as `struct '<1881d'`. It is never rebuilt from counts.
- **Validation:** download, build and verify all check that each RPM equals read_count × 1e6 / total to within half a print step, is zero exactly when the count is zero, and that the file sums to 1e6 within 0.01. Any violation is fatal.
- **Not emitted:** `read_count` and the `cross-mapped` Y/N flag.
- **Representation:** this is the pipeline's published normalized column, accepted as `native_numeric` on the STAR TPM precedent.

## Accepted output

| Measure | Value |
|---|---|
| Primary series | `gdc_tcga_mirna_rpm_f64` (float64, little-endian, ieee754) |
| Samples | 9,879 (9,691 Primary Tumor + 188 LAML peripheral blood), 32 projects |
| Samples per project | 36 (CHOL) to 1,078 (BRCA) |
| Values | 18,582,399 (1,881 per sample) |
| Bytes | 148,659,192 (15,048 per sample) |
| Zero fraction per sample | 0.462–0.863, median 0.668 (0.668 pooled) |
| Distinct values per sample | 110–412, median 236 |
| Per-sample maximum | 59,615.79–888,677.78, median 275,337.77 |
| float32-exact nonzero values | 400 of 6,165,317 (builder); 5 of 124,676 in a 200-sample judge subset |
| Strict v2 | STRONG: best_bf 6.95, gap_pct -17.62, top op `zl.tokenize_numeric_sorted` |
| Nearest neighbour | `cdaweb_mms1_hpca_brst_hplus_flux_f64`: fdist 0.263, d_bf 0.50, c_top3 0.58; not a clone |

The local build and an independent byte-for-byte re-derivation in `verify.sh` both completed successfully against the pinned bundles.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I re-ran it; 9,879 samples and 148,659,192 bytes verified, 32 projects.
- **build.sh:** reads only local `.data/downloads/.../batches/*.tar.gz`; no network calls and no credentials in any script.
- **Raw cross-check:** for three members (batches 0, 37 and 98), every stored double quantized to 1e-6 equals its TSV token on all 1,881 rows.
- **Byte sanity on 8 random samples:**
  - all values finite and non-negative
  - each vector sums to exactly 1,000,000.0000
  - nonzero values sit on one count × scale lattice per file (0 off-lattice)
  - the minimum nonzero value equals 1e6/total reads
- **float_format:** `ieee754` in the manifest and in all 9,879 index rows.
- **Duplicates:**
  - 9,879 unique cases, aliquots and samples
  - no byte-identical samples, enforced by build and verify
  - no duplicated (min_nz, max) signatures
  - log1p cosine over 200 samples has median 0.928 and maximum 0.992; the maximum is two different BRCA tumors, which is ordinary same-tissue similarity
- **Fill:** 112 hairpins are zero in all samples (unexpressed miRBase entries). Pooled zeros are 66.8%, under the 80% fill threshold.
- **Rights:** I opened the GDC data-access-policies page and confirmed the NIH GDS quote. A live `/files` probe of 4 random pinned UUIDs returned access=open, miRNA Expression Quantification, BCGSC miRNA Profiling and Illumina, with md5 and size equal to `sources.tsv`.
- **Novelty:**
  - Term search (mirna, mirnaseq, microrna, reads_per_million, bcgsc, mirbase) found only this candidate.
  - `--type`/`--instrument`/`--archive` returned 0/0/0.
  - `novelty.py --url` crashed on another recipe's malformed URL (a tool issue, not the candidate's). A manual grep shows that the other GDC-host recipes use different data types and files.
- **Homogeneity:** one workflow, annotation, unit and sample class. Analyte codes R/H/T and GA/HiSeq eras are the same assay and quantity.

**Minor notes, not blocking:**
- The README's "~63% of nonzero values have ≤7 significant digits" comes from a 150-file author subset.
- The builder's 82,019,110 transferred bytes differ slightly from the 81,602,450 bundle bytes on disk recorded in the download log.
