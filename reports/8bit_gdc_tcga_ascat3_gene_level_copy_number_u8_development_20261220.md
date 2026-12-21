# GDC TCGA ASCAT3 gene-level copy number uint8 development

## Outcome

Accepted `gdc_tcga_ascat3_gene_level_copy_number_u8` after one repair cycle.

This is the first copy-number family in the corpus. Each sample holds the integer total DNA copy number of one TCGA tumor, gene by gene. ASCAT3 calls it from an Affymetrix SNP 6.0 tumor/matched-normal array pair, and the GDC harmonized pipeline projects it onto GENCODE v36 genes. The only other local GDC recipe, `gdc_somatic_mutations`, stores mutation start positions as u32. That is a different endpoint (`/ssms`) and a different quantity.

The repair cycle made two changes:
- It dropped the 565 trailing chrY rows. ASCAT3 on SNP6 never calls them (0/1,995 files), so every sample used to end in a constant block of 255.
- It removed 109 byte-identical duplicate profiles, keeping the first occurrence.

## Source and rights

- Source: NCI Genomic Data Commons REST API (`/files` listing, `/data` POST bundles), open-access tier, data release 46.0.
- Pool: 10,632 open ASCAT3 "Gene Level Copy Number" files, all Affymetrix SNP 6.0, all TCGA, 33 projects, one file per case.
- Pinned selection: 1,995 file UUIDs with md5 and size in `sources.tsv`, fetched as 80 POST bundles (~2.17 GB). Each member is validated by md5 and size.
- Rights: GDC open data under the NIH Genomic Data Sharing Policy. Users must not attempt re-identification and must acknowledge the datasets, the GDC and the TCGA Research Network. This is not a Creative Commons grant. It is the same basis as the accepted `gdc_somatic_mutations` recipe (spdx NONE).

## Shape and conversion

- Natural record: one GDC `*.ascat3.gene_level_copy_number.v36.tsv`, i.e. one tumor aliquot analysed against its matched normal.
- Each file has 60,623 gene rows in a fixed GENCODE v36 order. The order is checked by a pinned sha256 over gene_id, gene_name, chromosome, start and end for all rows.
- The `copy_number` column is a non-negative decimal integer, stored unchanged as uint8 for the first 60,058 rows (chr1..chr22, chrX).
- A blank cell (gene in an uncovered centromeric/acrocentric gap) becomes the declared sentinel 255.
- Values ≥255, negative values and non-integers are fatal. A called chrY cell is fatal. More than 20% blanks in a file is fatal.
- `min_copy_number` and `max_copy_number` agree with `copy_number` on ~99.9% of rows and are not emitted.
- Selection: per project, sort by file_id and take the first 62. This rule never looks at values.
- The only value-based step is keep-first byte-identical dedup in `sources.tsv` order. Dropped files are listed in `filtered/<id>/dropped_duplicates.tsv`.

## Accepted output

- Source files validated: 1,995 (33 projects)
- Byte-identical duplicates dropped: 109. By project: THCA 28, LAML 26, PAAD 11, THYM 9, PRAD 6, KIRP 4, UCEC 4, MESO 3, DLBC/KICH/LIHC/LUSC/SARC/TGCT 2 each, BLCA/BRCA/CHOL/LGG/LUAD/STAD 1 each.
- Primary samples: 1,886
- Primary values: 113,269,388; primary bytes 113,269,388
- Sample size: 60,058 values (min = median = max)
- Value shares: 2 = 54.53%, 4 = 17.53%, 3 = 13.85%, 1 = 7.09%, 5 = 2.69%, 6 = 2.56%, sentinel 255 = 0.40%. 0 occurs 30,713 times. Maximum value 143. 94 distinct byte values.
- Runs per sample: min 51 / median 92 / max 894. zlib-9 ratio median 0.0046.
- Single-valued samples: 5 (each unique).
- Strict v2: STRONG.
  - best_bf 243.15, top op `zl.range_pack`, gap_pct -7.11%.
  - Nearest family is `tr_train:cml_nokia_rsl_minmax_i8` (fdist 0.593).
  - No redundant series, no sibling clones, no interleave flags.
  - The fill warning is justified below.

## Judge checks

- `python3 tools/autocollect/gate.py staging/gdc_tcga_ascat3_gene_level_copy_number_u8`: PASS, no warnings.
- `bash staging/.../verify.sh`, run by the judge: PASS. Output: `verified source_files=1995 samples=1886 dropped_duplicates=109 bytes=113269388 flat=5 distinct_called=93`.
- `build.sh` reads only local bundles. No credentials in any script.
- Own stdlib inspection of all 1,886 samples:
  - Every sample is 60,058 bytes and has a unique sha256.
  - No sample retains the chrY 255 block.
  - The value histogram and run statistics are as listed above.
- Own independent decode of 6 members of `batch_041.tar.gz`: byte-identical to the stored samples, chrY uncalled.
- Fill warning: 648 samples (34%) have one value at ≥80% of genes, and the median per-sample mode share is 0.70. The dominant value is 2, the diploid baseline of near-diploid tumors (thyroid, AML, thymoma, low-purity pancreatic). This is real signal, not padding. The series-level share of 2 is 54.5%.
- Near-duplicates beyond exact copies:
  - 101 pairs within 10 genes of each other, involving 51 samples.
  - Most are near-flat profiles. The other 12 share recurrent arm-level karyotypes, e.g. LGG 1p/19q codeletion with 6,932 genes at 1.
  - Natural for copy-number material, and consistent with the previous judge's instruction to drop only exact duplicates.
- Rights:
  - Opened the GDC data-access-policies page and the TCGA citing page.
  - A live `/files` probe of 4 pinned UUIDs returned `access=open`, ASCAT3, Affymetrix SNP 6.0, with md5s equal to `sources.tsv`.
- Novelty:
  - `novelty.py --terms` found no copy-number family locally, in the registry, in the ledger or downstream.
  - `--type genomic_copy_number_call --archive nci_gdc_open_access` returned 0 recipes.
  - `--url` crashes on a malformed URL in another recipe (a tool bug), so a manual grep for `gdc.cancer.gov` was used. It finds only `gdc_somatic_mutations` and the unrelated `staging/gdc_cases`.
  - Labelled `new_quantity`: genome-ordered u8 tracks already exist (ChromHMM state bins, GC5base), but no copy-number magnitudes.
- Cosmetic, not blocking: the `build.sh` header comment still says "60,623 genes"; the code emits `N_EMIT = 60,058`.
