# ENCODE4 total RNA-seq RSEM transcript expected_count float64: development report

## Outcome

Accepted `encode_rsem_total_rnaseq_transcript_expected_count_f64`.

The recipe takes the per-transcript RSEM `expected_count` column from ENCODE4 uniform-pipeline total RNA-seq transcript quantifications. This is the expected number of fragments RSEM's EM assigns to each GENCODE V29 transcript, with multi-mapping fragments split fractionally.

It is distinct from the related families already in the corpus:
- `ncbi_geo_grch38_rnaseq_raw_counts_u32`: integer gene-level read counts.
- `gdc_tcga_star_gene_expression_tpm_f64`: gene-level TPM on a 1e-4 lattice.
- The existing ENCODE RNA-seq recipes: STAR RPM bigWig signal (f32), BAM TLEN (i32) and long-read CIGAR words (u32). They come from different file classes.

Novelty is labelled `new_content_same_modality`: bulk RNA-seq expression quantification vectors already exist at 32 and 64 bits.

## Source and rights

- Source: ENCODE portal file class `transcript quantifications` (tsv), ENCODE Processing Pipeline, assay total RNA-seq, GRCh38, GENCODE V29, status released.
  - Restricted to analysis step `bulk-rna-seq-rsem-quantification-step-v-1-0`. Kallisto files share the output_type and are excluded.
- Selection (frozen in `sources.tsv`): 2,035 search records → 1,022 RSEM files → 673 experiments (lowest RSEM file accession each) → 219 biosample terms (lowest experiment accession each) → every 3rd by experiment accession → 73 files.
  - By class: 31 primary cell, 23 tissue, 12 cell line, 7 in vitro differentiated.
  - Pipeline releases: ENCODE4 v1.2.3 (45), v1.2.1 (15), v1.2.4 (7), v1.1.0 (6).
- Every file is pinned by accession, ENCODE md5sum and file_size, and fetched anonymously from `encode-public.s3.amazonaws.com`.
- Downloaded: 2,293,548,586 bytes.
- License: ENCODE Data Use Policy for External Users. The page says: "External data users may freely download, analyze and publish results based on any ENCODE data without restrictions. This applies to all datasets, regardless of type or size". `download.sh` re-checks the sentence on every run. This is the same basis as the accepted ENCODE recipes.

## Shape and conversion

- Natural record: one RSEM `isoforms.results` TSV, which is one replicate of one experiment.
- Each file has 207,507 rows: 206,761 ENST transcripts plus 746 numeric-ID tRNA and ERCC/phiX spike-in rows.
- The transcript_id/gene_id order is sha256-pinned and identical in all 73 files.
- Each `expected_count` token must match `^(0|[1-9][0-9]*)\.[0-9]{2}$`. It is converted with `float()` and packed as `'<d'`, in stored row order with no rescaling.
- TPM, FPKM, IsoPct, the posterior columns and the length columns are not emitted.
- Float64 is native, not a widening:
  - RSEM computes in double precision.
  - Values reach 3.67e7, so cents need up to 31 bits.
  - Only 15–18% of nonzero values are exactly representable in float32.

## Accepted output

| Measure | Value |
|---|---|
| Primary series | `rsem_transcript_expected_count_f64` |
| Samples | 73 |
| Values per sample | 207,507 (1,660,056 bytes) |
| Total values | 15,148,011 |
| Total bytes | 121,184,088 |
| Zero fraction | 0.5704 overall; per file 0.436–0.771, median 0.564 |
| Distinct values per file | 20,747–45,114 |
| Per-file maximum | 0.93e6–3.67e7; global max 36,736,076.96 |
| Per-file fragment sum | 1.47e7–1.57e8, median 5.2e7 |
| Strict v2 | OK. Nearest `gdc_tcga_star_gene_expression_tpm_f64`: fdist 0.274, d_bf 0.427, c_top3 0.427, gap 4.81% vs 12.53%. Best bf 7.66 via `zl.tokenize_numeric_sorted`. No redundant, sibling, fill or interleave flags. |

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` gave PASS, no warnings.
- **Verify:** I ran `bash staging/<id>/verify.sh` myself and it passed in 33 s. It re-derives all 73 samples with an independent integer-cents parser and matches bytes, sha256, the 0.01 lattice, non-negativity, index min/max/zero/distinct counts and manifest totals.
- **Local build:** `build.sh` reads only `sources.tsv` and `.data/downloads`. The download log records 73 md5- and parse-validated files.
- **Bytes:** I decoded 6 samples spanning all classes with `struct '<d'`.
  - The nonzero minimum is 0.01. Medians are 16–95 and q99 is 3.3e3–1.4e4.
  - The maxima sit on RN7SL1 (ENST00000618786), MT-RNR2 (ENST00000387347) and MT-CO1 (ENST00000361624). That is physically right for total RNA-seq.
  - Exponents span 2^-7 to 2^24, and 12–16% of nonzero values are integers.
  - Log1p Pearson correlation between biosamples is 0.59–0.78. Pairs share only 139–664 equal nonzero positions, so the samples are not near-duplicates.
  - I also summarized all 73 samples (zero fraction, sums, distinct counts). None is degenerate.
- **Rights:** I read the downloaded `citing-encode.json`, and the no-restrictions sentence is present. There are no credentials in any script, and the data are aggregate per-transcript counts, so no personal data.
- **Novelty:** `novelty.py --terms rsem expected_count isoform transcript_quant ...`, `--type/--instrument/--archive` and `--vocabulary` found no transcript-level or RSEM family. `--url` crashes on every URL (an IPv6-parse bug in `novelty.py`), so the URL check relied on terms plus a `datasets/` listing. No other recipe uses these TSVs.
- **Accepted caveats:**
  - About 95% of downloaded bytes are discarded (1 of 19 columns kept). That is tolerable because the kept signal is 121 MB and ENCODE offers no column projection.
  - All samples share the GENCODE V29 row axis. That is the natural structure of the material.
