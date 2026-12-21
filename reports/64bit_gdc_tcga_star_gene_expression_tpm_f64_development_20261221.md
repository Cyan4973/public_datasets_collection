# GDC TCGA STAR - Counts gene expression TPM float64 development

## Outcome

Accepted `gdc_tcga_star_gene_expression_tpm_f64`.

Each sample is the per-gene RNA-seq expression of one tumor aliquot, in transcripts per million (`tpm_unstranded`). It comes from one open-access NCI Genomic Data Commons "STAR - Counts" gene expression quantification file of a TCGA case. Samples are stored as little-endian IEEE float64, in the fixed GENCODE v36 gene order of the file.

This is the first normalized TPM expression family in the corpus at any width. The existing expression families hold different quantities:
- `ncbi_geo_grch38_rnaseq_raw_counts_u32`: raw integer counts
- `cellxgene_kuppe_mi_visium_lognorm_expression_f32`: log1p-normalized spatial counts
- `tenx_chromium_3p_v3_filtered_umi_counts_u16`: UMI counts

The other GDC recipes are somatic-mutation positions (`gdc_somatic_mutations`) and ASCAT3 integer copy number (`gdc_tcga_ascat3_gene_level_copy_number_u8`). They use different files and quantities.

## Source and rights

- Source: NCI GDC REST API, open-access tier.
  - `/files` listing filter: `data_type = Gene Expression Quantification`, `analysis.workflow_type = STAR - Counts`, `access = open`, `cases.project.program.name = TCGA`.
  - Download: `/data/<file_id>`.
- Data release: 46.0 at authoring time. Selected files carry `data_release` "32.0 - 46.0".
- Pool: 11,505 open TCGA STAR - Counts files over 33 projects. 10,308 of them are the project's primary-tumor sample type.
- Pinned: 396 file UUIDs with GDC md5 and size in `sources.tsv`, 1,676,940,606 bytes in total.
- Rights: GDC open data under the NIH Genomic Data Sharing Policy (https://gdc.cancer.gov/access-data/data-access-policies). Users must not attempt to identify participants and must acknowledge the datasets and the repository.
  - The page sets no redistribution restriction.
  - This is not a Creative Commons grant (spdx NONE).
  - It is the same basis as the two accepted GDC recipes.

## Shape and conversion

- Natural record: one `*.rna_seq.augmented_star_gene_counts.tsv` file, which is one aliquot of one case.
- File validation: every file must have the gene model line `# gene-model: GENCODE v36`, the exact 9-column header, and the 4 `N_*` summary rows first. Exactly 60,660 ENSG rows follow, and their gene_id/gene_name/gene_type sequence must hash to a pinned sha256.
- Token validation: every `tpm_unstranded` token must be a non-negative decimal with exactly 4 fraction digits.
- Sum check: the per-file sum must be within 0.5% of 1e6.
- Conversion: `float(token)` is packed with `struct '<d'`. There is no rescaling.
- Excluded columns:
  - `N_*` rows: they carry no TPM.
  - `fpkm_unstranded` and `fpkm_uq_unstranded`: per-sample rescalings of the same counts.
  - The three integer count columns: a different quantity at a narrower width.
- Selection: one case and one sample per file, with the project's primary-tumor sample type ("Primary Tumor"; for TCGA-LAML, "Primary Blood Derived Cancer - Peripheral Blood"). Within each project, files are sorted by file_id and the first 12 kept, at most one per case. The rule never looks at values.
- Width: values sit on the pipeline's 1e-4 print lattice.
  - float32 represents only about 0.1% of nonzero values exactly.
  - 1e-4 fixed point exceeds 2^32 in 3 samples (realized maximum 5.56e9).
  - float64 is therefore the honest native width.

## Accepted output

| Field | Value |
|---|---|
| Samples | 396 (33 projects x 12; 384 Primary Tumor, 12 LAML peripheral blood) |
| Values per sample | 60,660 |
| Bytes per sample | 485,280 |
| Primary values | 24,021,360 |
| Primary bytes | 192,170,880 |
| Downloaded bytes | 1,676,940,606 |
| Pooled zero fraction | 0.466158 |
| Per-sample zero fraction | 0.130–0.633 (median 0.472) |
| Per-sample maximum | 8,166.9735–556,129.2767 (median 39,003.5737) |
| Per-sample distinct values | 13,769–29,420 (median 21,278) |
| Per-file TPM sum | 999,999.9769–1,000,000.0264 |
| Aggregate decoded SHA-256 (index order) | `bbe3056574fd91b4c246bb1a08adc8339a59754834c7885c3d378e787229d7c3` |
| Strict v2 | STRONG: best_bf 4.99, top op `zl.tokenize_numeric_sorted`, gap +12.53%, nearest `pudl_vcerare_county_hourly_solar_pv_capacity_factor_f64` at fdist 0.476; no redundant, sibling, fill or interleave flags |

The six samples above 2e5 TPM (five GBM, one LUAD) all peak at RN7SL1 (ENSG00000276168, misc_RNA). They are kept as published.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I ran it myself and it passed in about 35 s. It re-derives all 396 samples with an independent parser (split plus integer/10000.0) and checks:
  - bytes, sha256, index min/max, zero and distinct counts
  - uniqueness and degeneracy
  - the manifest totals
- **build.sh:** local-only. download.sh is curl-only and resumable, with no `--max-time` on the big transfers. The download log shows 396 files and 1,676,940,606 bytes.
- **Bytes, 7 samples across projects (struct):**
  - All values are on the lattice and non-negative. Raw exponents run from -12 to 16. Sums are about 1e6.
  - The first rows (TSPAN6, TNMD, DPM1) and the per-sample peak genes (MT-CO1/2/3, IGKC, FTL) are biologically plausible.
  - Five random raw TSV rows equal the stored doubles, which confirms the `tpm_unstranded` column.
- **Near-duplicates:** within-project log1p correlations are 0.82–0.98 (LAML, GBM, KIRC, OV, 66 pairs each). Cross-project correlations are 0.67–0.84. There are no near-duplicates.
- **Rights:** I opened the GDC data-access-policies page and confirmed the NIH GDS quote. A live `/files` probe of 4 pinned UUIDs returned `access=open`, Gene Expression Quantification, STAR - Counts, with md5 and size equal to `sources.tsv`. No credentials appear in any script.
- **Novelty:**
  - `novelty.py --type`/`--instrument`: 0 matches.
  - `--archive`: only the ASCAT3 u8 recipe.
  - `--terms`: only this draft.
  - Downstream le-u64 and 64bit datasets hold no expression family.
  - `novelty.py --url` crashes on full URLs with "Invalid IPv6 URL" (a tool defect). I did the URL dedup by grepping manifests instead: GDC appears only in the somatic-mutation, ASCAT3 and `gdc_cases` recipes.
- **Minor documentation nit, not blocking:** the README says four GBM and one LUAD sample exceed 2e5. The bytes show five GBM and one LUAD.
