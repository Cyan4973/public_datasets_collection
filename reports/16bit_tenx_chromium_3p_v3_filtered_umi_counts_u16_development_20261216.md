# 10x Chromium 3' v3/v3.1 filtered-matrix UMI counts uint16 development

## Outcome

Accepted `tenx_chromium_3p_v3_filtered_umi_counts_u16` after one repair cycle.

The recipe keeps the native integer unique-molecular-identifier (UMI) counts of Cell Ranger's `filtered_feature_bc_matrix`, which means every nonzero (gene, called-cell) entry whose feature is `Gene Expression`. It covers 22 public 10x Genomics Chromium Single Cell 3' v3/v3.1 libraries and stores them as little-endian uint16, one sample per library.

This is the first raw single-cell UMI-count family in the corpus. It differs from the existing gene-expression families:
- `ncbi_geo_grch38_rnaseq_raw_counts_u32` holds dense bulk RNA-seq read counts with zeros, at large magnitudes.
- `cellxgene_kuppe_mi_visium_lognorm_expression_f32` holds log-normalised spatial floats.
- `tenx_xenium_v1_transcript_qv_f32` comes from the same vendor but holds a different quantity.

Repair cycle 1 corrected three things: a false "ascending within cell" ordering claim, stale probe statistics, and partial checksum pinning. The rebuilt samples are byte-identical to the previous build.

## Source and rights

- Source: official 10x Genomics CloudFront distribution, `https://cf.10xgenomics.com/samples/cell-exp/<version>/<library>/<library>_filtered_feature_bc_matrix.tar.gz`
- Tarballs: 22, totalling 1,059,761,107 bytes (5.5 MB to 137.7 MB each). The size, ETag and SHA-256 of each object are pinned in `scripts/libraries.tsv` and enforced by download.sh, build and verify.
- License: CC BY 4.0. Each library's dataset page states: "This dataset is licensed under the Creative Commons Attribution 4.0 International (CC BY 4.0) license."
- License evidence: the live pages sit behind a browser checkpoint, so `download.sh` fetches 22 pinned raw Wayback `id_` snapshots (2026-04-19 to 2026-08-15). It fails unless each page carries the license sentence, the CC BY 4.0 link, the exact tarball URL of its library, and `Cell Ranger <version>`.
- Safety: only count values are emitted. There are no barcodes, gene names or reads. Human material is de-identified vendor demonstration samples.

## Shape and conversion

Each natural record is one library's published Cell Ranger filtered gene-barcode matrix. Conversion steps:
1. `features.tsv.gz` column 3 gives a mask of the Gene Expression rows. Antibody Capture rows from the TotalSeq-B/CSP libraries (634,747 entries in total) are dropped.
2. `matrix.mtx.gz` must start with `%%MatrixMarket matrix coordinate integer general`, and its dims must match the feature and barcode counts.
3. Every kept value must satisfy 1 ≤ v ≤ 65535. Anything else is fatal; nothing is clipped.
4. The entry count must equal the header nnz.

The stored order is kept: column-major by cell barcode. Within each cell, the 10 Gene-Expression-only Cell Ranger 3.0.0/3.0.2 libraries list gene rows in descending order, and the other 12 in ascending order. Build and verify each derive this direction per library, fail on any non-monotonic cell, duplicate row or mixed library, and record the direction as `within_cell_row_order` in the index. There are no auxiliary series.

Scope:
- Cell Ranger versions: 3.0.0 (9 libraries), 3.0.2 (6), 4.0.0 (4), 6.0.0 (3). All predate the Cell Ranger 7 intronic-counting default.
- Tissues: human PBMC (10), E18 mouse brain (5) and heart (2), MALT lymphoma, Hodgkin's lymphoma, glioblastoma (2) and breast IDC.
- Out of scope: 5', multiome, v2, LT/HT, nuclei, CellPlex/multi, barnyard, CRISPR and 7.x libraries, plus raw (unfiltered) matrices.

## Accepted output

- Libraries validated: 22, with 115,885 called cells in total
- Primary samples: 22
- Primary values: 281,009,859
- Primary bytes: 562,019,718
- Minimum sample: 1,397,637 values (pbmc_1k_protein_v3)
- Median sample: 11,010,648.5 values
- Maximum sample: 37,305,803 values (SC3_v3_NextGem_DI_Neuron_10K)
- Per-library fraction of ones: 0.50–0.69
- Per-library maxima: 1,415–26,207
- Distinct values per library: 491–3,849
- Aggregate decoded SHA-256 (samples concatenated in index order): `be3a5b2b2cee37831be98ab69afb6c19e0cd48a3193222585dbce2d47792f3ad`
- Strict v2: STRONG. The nearest family is `cloudnet_lindenberg_ld40_spf_backscatter_u16` (fdist 0.5047, d_bf 0.116, c_top3 0.457). best_bf is 6.865, the production gap is 0.0%, and mode_share is 0.685. There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/tenx_chromium_3p_v3_filtered_umi_counts_u16` gave PASS with no warnings.
- **Verify:** I ran `bash staging/.../verify.sh` myself; it exited 0. Output: `selftest_ok values=119928 dropped_non_gex=72`, all 22 libraries re-derived byte-for-byte along the independent path (streaming tar, zlib, set filter, `int.to_bytes`), then `verify_ok samples=22 bytes=562019718`.
- **Network:** build.sh and verify.sh use only local `.data/downloads` files. The helper has no curl and no urllib, socket or requests import.
- **Independent decode:** my own decoder (`tarfile` + `gzip` + `struct`, in `/tmp/autocollect/<id>/`) reproduced 4 libraries byte-for-byte: pbmc_1k_protein_v3, heart_1k_v3, Parent_NGSC3_DI_HodgkinsLymphoma and Brain_Tumor_3p. Between them they cover Cell Ranger 3.0.0, 4.0.0 and 6.0.0, with and without antibody rows.
- **Distributions:** heavy-tailed integer counts, as expected for UMI counts. About 50–65% ones and 17–19% twos; p99 is 52–70, p99.9 is 191–298, and maxima are in the thousands. Median nonzeros per cell run 1,696–3,027.
- **Width:** u16 is the minimal lossless width, since every library exceeds 255.
- **Row direction:** I classified the first 3 M entries independently. heart_1k_v3 and 5k_pbmc_v3_nextgem are fully descending; pbmc_1k_protein_v3 and Brain_Tumor_3p are fully ascending. This matches the index and documentation.
- **Near-twins:** the 5k_pbmc_v3 and 5k_pbmc_v3_nextgem samples are distinct data. Position agreement is 0.44, about what two independent draws give, and their maxima differ (17,480 vs 3,799).
- **Rights:** I checked the CC BY 4.0 sentence, the license link and the exact tarball URL in 3 local page snapshots. The download log shows 22 `license_ok` and 22 `tar_ok` lines and no warnings. No credentials appear in any script.
- **Novelty:** `novelty.py --url` crashed on an unrelated corpus URL (urlparse "Invalid IPv6 URL"). I re-ran it through a `/tmp` wrapper that tolerates bad URLs. The host matches only the Xenium QV recipe. The single-cell, Chromium and Cell Ranger terms match only this candidate. The type/instrument/archive queries each return 0. There is no single-cell UMI family downstream.
