# CELLxGENE Tabula Muris Senis FACS Smart-seq2 raw read counts float32 development

## Outcome

Accepted `cellxgene_tabula_muris_senis_facs_smartseq2_raw_read_counts_f32`. It holds the stored nonzero values of the raw count matrix (`raw/X/data`) of the per-tissue FACS Smart-seq2 datasets in the CZ CELLxGENE Discover collection *Tabula Muris Senis* (0b9d8a04-bb9d-44da-aa27-705bb65b54eb).

The source does not convert the values: each one is the integer number of reads assigned to one gene in one FACS-sorted mouse cell, and the CELLxGENE schema stores it as IEEE float32.

How it differs from related families:

| Family | Difference |
|---|---|
| `cellxgene_kuppe_mi_visium_lognorm_expression_f32` (same host) | Different collection, assay and layer; holds continuous log-normalized `X` |
| `ncbi_geo_grch38_rnaseq_raw_counts_u32` | Dense bulk per-sample vectors including zeros, integer encoding |
| `tenx_chromium_3p_v3_filtered_umi_counts_u16` | Small UMI counts at 16 bits |

Novelty kind: new content in the known gene-count modality.

## Source and rights

- **Source:** 21 dataset-version h5ad files at `https://datasets.cellxgene.cziscience.com/<dataset_version_id>.h5ad`, resolved through the public curation API.
- **Pinning:** each file is pinned in `sources.tsv` by dataset_version_id, file size and S3 ETag. `download.sh` re-checks the pinned size, assay, cell count, title and raw-data location against the live collection record.
- **Selection:** assay exactly `['Smart-seq2']` (titles are unreliable: the Large-intestine suffixes are swapped), excluding the `All` union dataset. 23 per-tissue datasets qualify, holding 110,824 cells in total. A deterministic size rule drops the two largest, Bone marrow (14,517 cells) and Large intestine (8,311 cells), leaving 21 tissues and 87,996 cells.
- **License:** CC BY 4.0. The CELLxGENE Discover Data Submission Policy, fetched and checked by `download.sh`, says published data is accessible "subject to a CC-BY 4.0 license, meaning they can download, share, and use the data without restriction beyond providing attribution". This is the same evidence as the accepted Kuppe recipe.
- **Attribution:** Tabula Muris Consortium, Nature 583, 590-595 (2020), and CZ CELLxGENE Discover.
- **Safety:** mouse tissue, no personal data, anonymous access.

## Shape and conversion

Natural record: one tissue dataset, i.e. one h5ad file. Its `raw/X/data` array is one sample, in stored CSR order: cell by cell, with genes in index order inside each cell.

Decode path:
- The `raw/X/data` chunks (deflate, optionally after shuffle) are inflated, concatenated in chunk-B-tree order, truncated to the dataspace length, and written unchanged as little-endian f32.
- The reader is a strict pure-stdlib HDF5 reader, byte-identical to the accepted Kuppe recipe's reader.
- Only HDF5 metadata, `raw/X/data` chunks and `raw/X/indptr` chunks are fetched. The top-level log-normalized `X` and `raw/X/indices` are never downloaded.

Auxiliary series: `raw/X/indptr` is emitted as `raw_indptr_i64`. It maps values to cells and does not count toward acceptance.

Value policy, fatal in download, build and verify: values must be finite positive integers below 2^24, with at least 1,000 distinct values per tissue and a minimum of exactly 1. The CSR framing is also checked.

**Width.** The gate warns that every float is integral. This is not a widened code:
- every tissue's maximum is between 2^17 and 2^23 (246,991 to 8,487,520), and 46,617 values (0.022%) exceed 65,535, so no lossless 16-bit form exists;
- the only lossless integer alternative, u32, has the same width;
- float32 is the archive-native, schema-mandated dtype.

This matches the accepted `ncbi_geo_grch38_rnaseq_raw_counts_u32` precedent (0.0785% of values above 65,535). It does not resemble the WMAP and pilarnet rejections, whose integral floats never left the u16 range.

## Accepted output

| Measure | Value |
|---|---|
| Primary samples | 21 |
| Cells | 87,996 |
| Primary values | 211,962,536 |
| Primary bytes | 847,850,144 |
| Minimum sample | 1,899,704 values (aorta) |
| Median sample | 9,745,628 values (gonadal fat pad) |
| Maximum sample | 23,074,714 values (brain myeloid cells) |
| Auxiliary indptr | 21 samples, 704,136 bytes |
| Download on disk | 452,565,615 bytes, including the 22,923,002-byte Aorta control file |

Per-tissue statistics:
- medians are 42-118;
- p99 is 2,136-8,986;
- maxima are 246,991-8,487,520;
- distinct values are 17,179-48,360.

Strict v2 (driver):
- verdict OK, not redundant;
- best_bf 3.77, top op `zl.tokenize_numeric_sorted`, gap -0.05%;
- nearest is `tr_train:air_no2` (fdist 0.31, d_bf 0.39, c_top3 0.65);
- nearest local family is `jrc_glofas_flood_hazard_rp100_water_depth_f32` (fdist 0.36);
- no sibling, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS. Its single warning is answered above under Width.
- **Verify:** `bash verify.sh` run by me, exit 0, in about 50 s. All 21 tissues were re-decoded from the pinned blocks and matched byte for byte and by sha256. The index stats were re-derived from the stored f32. The control comparison of block decode against whole-file decode compared 20 blocks. Totals: 211,962,536 values, 847,850,144 bytes.
- **Local build:** `build.sh` runs only the selftest and `tms.py build`. No network imports in `tms.py`, `selftest.py` or `h5ad_reader.py`. `diff` shows `h5ad_reader.py` is identical to the Kuppe reader, and `fetch_range.sh` differs only in its User-Agent.
- **Independent decode cross-check:** nnz/cell equals the curation API's `mean_genes_per_cell` to 3 decimals for all 21 tissues, and the cell counts match the API.
- **Bytes** (5 tissues inspected with `array`):
  - all values are positive integers;
  - value 1 is 9-11% of values, with a smooth decay over small counts;
  - order-0 entropy is 8.1-9.3 bits per value;
  - exponents span 18-22 binades;
  - the low byte is 0x00 in every sampled value, the expected integer-in-float32 pattern;
  - per-cell read totals have a median of 0.44-0.89M and a minimum of about 2.5k, consistent with the consortium's FACS QC.
- **Extreme values:** they sit in a few whole, deeply sequenced cells (pancreas: 11 of 3,384 cells above 10M reads). Each such cell has several genes in the millions and thousands of nonzeros, which is coherent with indptr and not a decode artifact.
- **Selection:** `collection.json` lists 23 Smart-seq2 per-tissue datasets plus the `All` union, whose 110,824 cells equal the sum of the tissues. The 21 kept plus the 2 dropped reproduce 87,996 cells.
- **Rights:** I read the CC-BY 4.0 sentence in the fetched Data Submission Policy page myself. A grep found no credentials in any script.
- **Novelty:** checked with a `/tmp` copy of `novelty.py`, patched only to tolerate an existing malformed recipe URL.
  - URL check: same host as Kuppe only.
  - Terms (tabula muris, smart-seq2): no prior matches.
  - Breadth keys: 0 matches for the type, 0 for the instrument line, and Kuppe only for the archive.
  - Closest vocabulary types: `rnaseq_gene_read_counts` (u32) and `single_cell_umi_counts` (u16).
  - Labelled `new_content_same_modality`. The manifest says `new_quantity`, which is descriptive only.
- **Minor prose nit, not blocking:** the README and manifest say mice aged "1-30 months". That is the atlas-wide age range; the FACS arm itself tops out at 24 months.
