# NCBI GEO GRCh38.p13 RNA-seq raw gene read counts uint32 development

## Outcome

Accepted `ncbi_geo_grch38_rnaseq_raw_counts_u32`. Each sample is one GEO sample (GSM). It holds the raw, unnormalized read count of each of 39,376 NCBI-annotated human genes. NCBI GEO computes these counts itself by re-processing the sample's public SRA runs with one uniform pipeline: alignment to GRCh38.p13, then counting reads per NCBI GeneID.

This is the corpus's first bulk RNA-seq integer expression family. The nearest families do not cover it:
- `encode_hic_intrachrom_1mb_contact_counts_u32` holds chromatin contact counts, a different quantity.
- `cellxgene_kuppe_mi_visium_lognorm_expression_f32` holds log-normalized floats.
- The other two GEO recipes hold microarray scanner intensities.

## Source and rights

- Source: https://ftp.ncbi.nlm.nih.gov/geo/rnaseq_counts/. On 2026-12-16 it held 263 `GSE<k>nnn/` directories with 27,714 raw_counts matrices, about 21.4 GB.
- Selection: per directory, the lowest-numbered `GSE<n>_raw_counts_GRCh38.p13_NCBI.tsv.gz` whose listed and exact size is 200,000-800,000 bytes. This gives 262 matrices totalling 109,463,681 bytes with 1,983 header GSMs; GSE14nnn has no matrix in the window.
- Pinning: each file is pinned in `sources.tsv` by name, size, Last-Modified, GSM count, first/last GSM and sha256.
- Row order reference: `annot/Human.GRCh38.p13.annot.tsv.gz`, 4,417,321 bytes, sha256 `a0b6ff49…efea`. The GeneID order hash `454511bd…2299` is enforced on the annotation and on every matrix.
- Rights: NCBI public data (LicenseRef-NCBI-Public-Data). The evidence:
  - `README.ftp` says "ALL DATA HERE IS PUBLIC, NON-SENSITIVE, UNRESTRICTED SCIENTIFIC DATA SHARING AMONG SCIENTIFIC COMMUNITIES". `download.sh` re-checks this sentence on every run.
  - The NCBI policies page, Molecular Data Usage section, covers "gene expression" databases: "NCBI itself places no restrictions on the use or distribution of the data contained therein."
  - The matrices are NCBI-generated, and per the same page, "Information that is created by or for the US government on this site is within the public domain."
  - The accepted GEO recipes `ncbi_geo_gpl5423_scanarray_cdna_scan_u16` and `ncbi_geo_mm285_methylation_idat_mean_u16` use the same basis.
  - The GEO `rnaseqcounts.html` and `disclaimer.html` pages serve a reCAPTCHA to this environment, so they were not read.
- Safety: the output is gene-level aggregate counts only, with no reads, genotypes or sample metadata. GEO excludes controlled-access dbGaP data.

## Shape and conversion

- Validation of each matrix, in download, build and verify:
  - complete gunzip and exact pinned size and sha256
  - header `GeneID` plus unique GSM ids matching the pin
  - exactly 39,376 rows, no ragged rows, pinned GeneID order
  - every token matches `^(0|[1-9][0-9]*)$` and is at most 2^32-1
- Conversion: each GSM column is written unchanged as little-endian uint32, one 157,504-byte `.bin` per GSM. There is no normalization or gene filtering. FPKM and TPM siblings are never used, and GeneIDs are not emitted.
- Selection: at most the first 50 GSMs per matrix (never binds; the largest matrix has 24). Duplicate GSM ids are skipped. Near-empty columns (<1,000 nonzero genes or <100,000 reads) are dropped. Byte-identical columns are dropped.
- Skips: only the 24 GSMs of GSE38003 were dropped, as near-empty (at most 7,633 reads each).
- Width: uint32 is the native width. 1,892 of 1,959 samples have a maximum above 65,535. Only 0.0785% of values exceed 65,535, and one value exceeds 2^24. The mostly-zero upper bytes come from the count distribution, not from widening.

## Accepted output

- Matrices: 262, of which 261 contribute samples
- Primary samples: 1,959 (one per GSM), at most 19 from any one series
- Values per sample: 39,376 (fixed)
- Primary values: 77,137,584
- Primary bytes: 308,550,336
- Overall zero fraction: 0.4119
- Per-sample max: min 1,540, median 402,225, max 17,330,990
- Per-sample library size: min 178,589, median 22.5M, max 300.9M
- Strict v2: STRONG. Nearest family is `nasa_pds_maven_ngims_l1b_neutral_counts_u32` (fdist 0.4228, d_bf 0.2185, c_top3 0.2896). best_bf is 4.52 and the transformer gap is 0.84%.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/ncbi_geo_grch38_rnaseq_raw_counts_u32` passed with no warnings.
- **Verify:** I ran `bash verify.sh` (selftest plus an independent streaming re-parse of all 262 matrices): "verify ok: matrices=262 samples=1959 bytes=308550336". build.sh and verify.sh make no network calls.
- **Pins:** all 262 sha256 pins are 64-hex and unique, and they equal `download_plan.tsv`.
- **Bytes, decoded:** I decoded 6 spaced samples with `struct '<I'`. Values are non-negative integers and the same top genes recur across samples. My own gzip/TSV parse of GSE114003, column GSM3130446, reproduces that sample exactly.
- **Bytes, distribution:** from the index, zero fraction is median 0.413 (p99 0.865) and distinct values are median 3,736 (min 228).
- **Replicates:** within-series total-variation distance has median 0.088 and minimum 0.0096, so no pair is identical. Across series the median is 0.46.
- **Fill warning:** justified. mode_share 0.858 is the maximum over 6 sampled files. Only 24 of 1,959 samples, from GSE30017 and GSE128004, are at least 85% zeros. The zeros are native counts for unexpressed genes, not a fill code.
- **Novelty:** `novelty.py` on the URL and on the terms rnaseq_counts, raw/read/gene counts, GRCh38, RNA-seq, featurecounts, htseq and "gene expression" finds only same-host or unrelated matches and no downstream match. `--type`, `--instrument` and `--archive` each return 0.
- **Rights:** I read README.ftp locally and fetched the NCBI policies page with curl. I confirmed the GEO pages still show a reCAPTCHA.

Minor note, not blocking: running `scripts/discover.py --out sources.tsv` writes `-` in the sha256 column, which would drop the pins. Re-pin from `download_plan.tsv` after any re-resolution.
