# CELLxGENE Kuppe MI Visium log-normalized expression float32 development

## Outcome

Accepted `cellxgene_kuppe_mi_visium_lognorm_expression_f32`. It holds the log-normalized spot-level gene-expression matrices of every 10x Visium Spatial Gene Expression V1 section with `x_approximate_distribution = NORMAL` in the CZ CELLxGENE Discover collection *Spatial multi-omic map of human myocardial infarction* (Kuppe et al., Nature 608, 766-777, 2022).

This is the corpus's first gene-expression matrix family at any width, locally or downstream. The nearest existing families measure different quantities:
- methylation IDAT bead means (u16)
- microarray scan images (u16)
- eQTL p-values (f64)
- ATAC fold-change tracks (f32)

## Source and rights

- Source: CELLxGENE curation API record of collection `8191c283-0816-424b-9b61-c3e1d6258a77` (collection_version `d6872966-…`, revised 2026-06-11), plus 27 immutable dataset-version h5ad files at `https://datasets.cellxgene.cziscience.com/<dataset_version_id>.h5ad`.
- Pinning: each file is pinned by size and S3 multipart ETag in `sources.tsv`. The API publishes no checksum. Every 256 KiB range block must come back as HTTP 206, with `Content-Range` total equal to the pinned size and the pinned ETag.
- Full-file bytes: 5,038,287,165. Bytes actually downloaded: 265,165,039, of which 139 MB are range blocks and 126 MB are the complete RZ_P11 control file.
- License: CC BY 4.0. The CELLxGENE Discover Data Submission Policy, on the "Contribute and Publish Data" page that download.sh fetches and checks, says published data are accessible "subject to a CC-BY 4.0 license, meaning they can download, share, and use the data without restriction beyond providing attribution to the original data contributor(s)". The CELLxGENE Census README corroborates this. Attribution goes to Kuppe et al. 2022 and CZ CELLxGENE Discover.

## Shape and conversion

Natural record: one Visium tissue section, which is one CELLxGENE dataset version and one h5ad file. The primary sample is that file's complete `X/data` array:
- AnnData `csr_matrix` stored as H5T_IEEE_F32LE, deflate level 4, 11,583-element chunks.
- Inflated, concatenated in chunk-offset order, truncated to the dataspace length.
- Written unchanged as little-endian float32.

The values are `log1p(UMI count × 10,000 / spot total)` for every stored nonzero (spot, gene) entry, in CSR order.

Auxiliary series `x_indptr_i64` holds the native int64 CSR row pointer (4,993 values per section). It does not count toward acceptance.

Not emitted: `raw/X` integer counts, `X/indices`, obs/var/obsm and the images.

Excluded data:
- the one Visium section with a null distribution (RZ_P6 ACH0021)
- the snRNA-seq and snATAC-seq datasets

The decoder is a strict pure-stdlib HDF5 reader:
- v0/v1 superblock, v1 object headers, symbol-table groups, v1 chunk B-trees
- deflate, optionally after shuffle; any other filter, a nonzero filter mask, or a chunk-grid gap is rejected
- synthetic selftest run on every build

## Accepted output

- Primary samples: 27, one per section, from 20 donors. Zones: control 4, FZ/FZ_GT 5, GT_IZ 4, IZ/IZ_BZ 5, RZ/RZ_BZ/RZ_FZ/RZ_GT 9.
- Primary values: 178,015,490
- Primary bytes: 712,061,960
- Sample size: minimum 2,626,136 values (FZ_P18), median 5,344,787 (RZ_BZ_P12), maximum 14,251,019 (GT_IZ_P9_rep2)
- Non-empty spots: 88,704 in total, 1,890-4,659 per section
- Value range: per-section minimum 0.168-0.786, per-section maximum 6.10-8.19
- Distinct values per section: 22,166-151,877
- Auxiliary: 27 × 4,993 int64 values, 1,078,488 bytes
- Breadth (driver zlsim): OK. Nearest family is downstream:appl_temp at distance 0.0738, loss -0.0144.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I re-ran it and it exited 0.
  - All 27 sections were re-decoded and matched bytes and sha256, with no duplicates.
  - The control check passed: the block decode of RZ_P11 equals its whole-file decode, and all 13 blocks are byte-identical to the file.
  - The per-spot log1p ladder's worst deviation is 0.0018, against a 0.01 tolerance.
- **build.sh:** confirmed local-only. The Python tools import no network modules.
- **Bytes** (stdlib `array` on four sections):
  - Exponents fall in 124-129, and no value has its low 16 bits zero, so these are true IEEE f32 values, neither bf16 nor widened integers.
  - The most common value covers at most 0.23% of a sample and the top 10 at most 1.6%.
  - Each spot holds about 15-26 distinct values, with 63-76% of entries at count 1.
  - zlib-9 gives 0.40-0.50 bytes per value.
- **Homogeneity** (all 27 sections):
  - The per-spot sum of expm1(v) has a maximum of exactly 10,000.0 and medians of 9,568-9,993, so every section shares one normalize_total(1e4)+log1p pipeline.
  - Sums fall slightly short of 10,000 because X is gene-filtered: on RZ_P11, raw/X has 3.77M nonzeros against 2.97M in X.
  - All 28 Visium datasets are `is_primary_data`, single-section, with 35,477 features.
- **Rights:** I read the fetched Submission Policy text myself. No credentials appear in any script. Only expression values are emitted; donor labels are study pseudonyms.
- **Novelty:** `novelty.py` URL and term checks, and `--type/--instrument/--archive`, return no matches outside this recipe. The vocabulary has no expression type, and a scan of the downstream family names finds no expression family.
- **Minor note:** the README keeps some pre-build estimates ("about 160M values", "about 10^4 distinct values"). The manifest and this report give the realized numbers.
