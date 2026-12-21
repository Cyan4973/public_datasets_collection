# GDC TCGA STAR - Counts Gene Expression TPM (float64)

Per-gene RNA-seq expression in transcripts per million of TCGA primary tumors,
as published by the NCI Genomic Data Commons (GDC) harmonized mRNA pipeline:
STAR 2-pass alignment to GRCh38 and STAR gene counts on GENCODE v36,
augmented with TPM/FPKM. One sample = one GDC
`*.rna_seq.augmented_star_gene_counts.tsv` file (one tumor aliquot of one
case), stored as its `tpm_unstranded` column over the 60,660 ENSG genes in the
fixed file order (the 4 `N_*` alignment summary rows are dropped).

- Source: https://api.gdc.cancer.gov/ (`/files` listing, `/data/<file_id>` download), open-access tier
- Pipeline docs: https://docs.gdc.cancer.gov/Data/Bioinformatics_Pipelines/Expression_mRNA_Pipeline/
- Pool at authoring time (GDC Data Release 46.0): 11,505 open TCGA
  `STAR - Counts` files over 33 projects, 10,308 of them primary-tumor samples
- Realized scope: 396 pinned files (12 per project, all 33 projects),
  396 samples x 60,660 values = 24,021,360 float64 values, 192,170,880 bytes
  (485,280 bytes per sample); download 1,676,940,606 bytes

## License and rights

GDC open-access data, NIH Genomic Data Sharing Policy (unrestricted-access
tier). From https://gdc.cancer.gov/access-data/data-access-policies (checked
2026-12-21): "Any user accessing GDC open data must adhere to the NIH Genomic
Data Sharing (GDS) Policy which indicates that investigators who download
unrestricted-access data from NIH-designated data repositories should: Not
attempt to identify individual human research participants from whom the data
were obtained. Acknowledge in all oral or written presentations, disclosures,
or publications the specific dataset(s) or applicable accession number(s) and
the NIH-designated data repositories through which the investigator accessed
any data." No authentication is needed for open data. This is the same rights
basis as the accepted `gdc_somatic_mutations` and
`gdc_tcga_ascat3_gene_level_copy_number_u8` recipes; it is not a Creative
Commons grant. Cite the GDC (Grossman et al., NEJM 2016), the TCGA Research
Network, and the file UUIDs in `sources.tsv`.

## Selection (pinned in `sources.tsv`)

`scripts/select_sources.py` over the `/files` listing (`discover.sh` documents
the exact query and re-runs it):

- filter `data_type = "Gene Expression Quantification"`,
  `analysis.workflow_type = "STAR - Counts"`, `access = open`,
  `cases.project.program.name = TCGA` (no CPTAC, TARGET, or other workflows)
- one case and one sample per file; sample type must be the project's
  primary-tumor type: `Primary Tumor`, or for TCGA-LAML
  `Primary Blood Derived Cancer - Peripheral Blood` (1,197 normal,
  metastatic, recurrent, etc. files are skipped)
- per project: sort by `file_id` ascending, keep the first 12 files with at
  most one file per case, so replicate aliquots of the same tumor do not create
  near-duplicate profiles
- result: 396 files ordered by `(project_id, file_id)`; 384 Primary Tumor,
  12 LAML peripheral blood. The smallest project pool (CHOL) has 35 files.

The rule never looks at values.

## Why only `tpm_unstranded`, and why float64

- The file has 9 columns. `unstranded`, `stranded_first`, `stranded_second`
  are integer read counts (a narrower-width material). `fpkm_unstranded` and
  `fpkm_uq_unstranded` are per-sample linear rescalings of the same counts,
  i.e. symmetric siblings of TPM; one representative series is emitted.
- TPM is the pipeline's floating-point output printed with `%.4f`; values span
  exact zeros (13-63% per file, 46.6% pooled) up to a realized maximum of
  556,129.2767 (a TCGA-GBM sample where one gene takes >55% of the TPM mass;
  five GBM/LUAD samples exceed 2e5; typical maxima are ~1e4-6e4), with a
  log-normal-like body over ~7 decades, and the per-file sum is 1e6. In a
  1-in-20 sample check only 1,051 of 630,388 nonzero values (0.17%, values such
  as x.5 / x.25) are float32-exact, and 1e-4 fixed point of the realized
  maximum is 5.56e9 (> 2^32), so float64 is the honest width for the published
  decimals. Realized compression (1-in-20 samples): zlib-9 3.47x, xz 4.72x.

## Download

`download.sh` GETs each of the 396 files from
`https://api.gdc.cancer.gov/data/<file_id>` with `--http1.1` (HTTP/2 through
the proxy intermittently returned "Empty reply from server"),
`--retry-all-errors`, `-C -` resume and a stall-based speed limit (no
`--max-time`). Each file is downloaded to `<file_id>.tsv.part`, validated by
`scripts/star_tpm.py validate-file` (exact size, GDC md5, gene model line,
header, 4 `N_*` rows, 60,660 ENSG rows in the pinned order, 4-decimal
non-negative TPM, sum within 0.5% of 1e6), then renamed; a `.ok` marker
(size + md5) lets re-runs skip validated files. Up to 4 attempts per file.
Observed throughput ~0.7-1.2 MB/s, i.e. roughly 25-40 minutes in total.

## Build and verify

- `build.sh` runs a synthetic self-test of both parsers, then parses every
  file (csv module + `float()`), emits
  `samples/<id>/gdc_tcga_star_tpm_unstranded_f64/<project_id>.<file_id>.bin`
  (60,660 little-endian float64), writes `index/<id>/samples.jsonl` (with
  min/max computed from the stored float64 values, zero and distinct counts,
  TPM sum, GDC file id/md5, project, TCGA barcodes) plus
  `filtered/<id>/gene_order_gencode_v36.tsv` and `build_stats.json`.
  Byte-identical samples are fatal.
- `verify.sh` re-derives every vector with an independent parser (plain line
  splitting, integer fixed point / 10000.0, which equals the correctly rounded
  `float(token)`), and checks sample bytes, sha256, index fields, min/max,
  zero and distinct counts, uniqueness, degeneracy (< 1,000 distinct values or
  > 90% zeros is fatal), and the manifest `sample_count`/`total_size_bytes`.

## Notes and risks

- The values lie on a 1e-4 decimal lattice (pipeline print precision); this is
  the published representation, stored as parsed.
- Gene order is fixed and identical in every sample, so the same genes are high
  in every vector (housekeeping, mitochondrial) while tissue-specific genes
  vary by project; this cross-sample structure is part of the material.
- The extreme maxima (>2e5 TPM in four GBM and one LUAD sample) are all
  RN7SL1 (ENSG00000276168, ~300 nt misc_RNA): a short, abundant non-polyA
  RNA that TPM's length normalization inflates in some library preps. This is
  genuine published pipeline output, kept as is (no value-based filtering).
- 44 `_PAR_Y` rows are present in GENCODE v36 and are kept as published
  (typically zero).
