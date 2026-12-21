# CELLxGENE Tabula Muris Senis FACS Smart-seq2: raw single-cell gene read counts (float32)

The stored nonzero values of the **raw count matrix** (`raw/X`) of the
per-tissue FACS Smart-seq2 datasets in the CZ CELLxGENE Discover collection
*Tabula Muris Senis* (Tabula Muris Consortium, "A single-cell transcriptomic
atlas characterizes ageing tissues in the mouse", Nature 583, 590-595, 2020,
doi:10.1038/s41586-020-2496-1). These are full-length, plate-based Smart-seq2
libraries of FACS-sorted single cells from C57BL/6JN mice aged 1-30 months,
counted per gene by the consortium (STAR alignment plus per-gene read counting).

## What is collected

- **Primary series `raw_read_counts_f32`**: one sample per tissue dataset,
  holding the h5ad `raw/X/data` array (AnnData `csr_matrix`, native IEEE
  float32 LE), byte-identical to the decoded HDF5 dataset. Each value is the
  integer number of reads assigned to one gene in one cell. Only nonzeros are
  stored, in CSR order: cell by cell, with genes in stored index order inside a
  cell.
- **Auxiliary `raw_indptr_i64`**: the CSR row pointer (cell_count + 1 values),
  which maps values to cells. It is alignment metadata and does not count
  toward acceptance.
- Not emitted or fetched: the top-level `X` (log-normalized, continuous),
  `raw/X/indices` (int64 gene indices, most of each file's raw block), and
  `obs`/`var`/`obsm`/`uns` beyond the title and schema strings.

Probe statistics from five tissues (aorta, brown adipose tissue, diaphragm,
kidney, spleen; 18.5M values): every value is an integer, the minimum is 1,
medians are 42-99, p99 is 3,700-9,000, maxima are 0.65M-4.1M, and 0.01-0.06%
of values exceed 65,535. Each tissue has 20-27k distinct values, and no cell is
empty. The integers therefore do not fit in 16 bits, and the stored float32
exponent spans about 22 binades.

Natural record = one tissue dataset = one CELLxGENE dataset version = one h5ad
file.

Realized build (2026-12-21): 21 tissues, 87,996 cells, 211,962,536 values,
847,850,144 primary bytes (plus 704,136 auxiliary indptr bytes). Values per
tissue range from 1.90M (aorta) to 23.07M (brain myeloid cells), with a median
of 9.75M. Every tissue has minimum 1. Maxima run from 246,991 (mammary gland)
to 8,487,520 (pancreas). Per-tissue medians are 42-118 and p99 is
2,136-8,986. Distinct values per tissue range from 17,179 to 48,360.
46,617 values (0.022% overall, 0.001-0.058% per tissue) exceed 65,535.

## Selection (`discover.sh`, `scripts/discover.py`)

From the collection record (`0b9d8a04-bb9d-44da-aa27-705bb65b54eb`, 42
datasets):

1. Keep datasets whose assay labels are exactly `["Smart-seq2"]`. The filter
   uses the assay, **not the title**. The collection holds 10x 3' v2
   per-tissue datasets under near-identical titles, and the two
   Large-intestine datasets carry swapped title suffixes: the 8,311-cell
   dataset titled "... - 10x" is the Smart-seq2 one by assay,
   `feature_count` 21025 and cell count.
2. Drop the `All - ...` union datasets, which duplicate the per-tissue cells.
3. Require schema 7.1.0, no tombstone, one H5AD asset, one tissue,
   `feature_count` 21025 and `raw_data_location` `raw.X`.
4. Apply a size cap. All 23 tissues would come to about 1.11 GB of primary
   float32, over the 1 GB repository cap. The tissues with the largest
   estimated primary size (4 × cell_count × mean_genes_per_cell) are dropped
   one at a time until the estimate is at most 900 MB. That drops **Bone
   marrow** (14,517 cells, ~148 MB) and **Large intestine** (8,311 cells,
   ~119 MB). No tissue is sharded.

Each file's `dataset_version_id`, size and S3 ETag (from a one-byte range GET)
are pinned in `sources.tsv`.

## Download (range-based)

`download.sh`:

1. runs the synthetic self-test, fetches the CELLxGENE "Contribute and
   Publish Data" page, and requires the Data Submission Policy CC-BY 4.0
   sentence;
2. fetches the collection record and requires every pinned version to be
   listed with the same size, assay `["Smart-seq2"]`, cell count, title and
   raw-data location;
3. iterates `tms.py meta-plan`. Each round, the HDF5 walk of every tissue
   (superblock → root symbol table → `raw` → `raw/X` group and attributes →
   `raw/X/data` and `raw/X/indptr` headers and v1 chunk B-trees → `uns`
   strings) reports the next aligned 256 KiB block it lacks. Once the B-trees
   are read, it reports every block holding `raw/X/data`/`raw/X/indptr`
   chunks. `scripts/fetch_range.sh` fetches each block and requires HTTP 206,
   `Content-Range: bytes a-b/<pinned size>`, the pinned ETag and an exact
   length;
4. downloads one complete control file (Aorta, 22.9 MB);
5. `tms.py inventory` decodes and validates all 21 tissues. It checks that
   the control tissue's block decode equals its whole-file decode and that
   every fetched block equals the control file's bytes at that offset.

In the probe, `raw/X/data` deflates to about 1.9 bytes per value (Aorta:
3.64 MB for 1.9M values in 256 chunks of 7,421 values). The realized download
was 452,534,019 bytes including the control file.

## Decode

`scripts/h5ad_reader.py` is copied **verbatim** from the accepted
`cellxgene_kuppe_mi_visium_lognorm_expression_f32` recipe. It is a strict
pure-stdlib HDF5 reader: superblock v0/v1, v1 object headers with
continuations, symbol-table groups, attributes including vlen strings, layout
v3, v1 chunk B-trees, and deflate with an optional preceding shuffle. It
rejects Fletcher32 and every other filter rather than skipping them.
`scripts/fetch_range.sh` is also copied, with only the User-Agent changed.
`scripts/tms.py` is the recipe tool (adapted from `kuppe.py` to the nested
`raw/X` group and to an integer-count value policy). `scripts/selftest.py`
hand-writes h5ad-shaped HDF5 files with a decoy log-normalized top-level `X`
and a nested `raw/X`. It checks exact round-trips (superblock v0/v1,
deflate/shuffle+deflate, int64/int32 indptr) and BlockStore convergence, and
checks that 15 corrupted variants are rejected: filters, endianness, chunks,
encoding, a non-integral, zero or NaN count, a count of 2^24, indptr end,
title, cell count, EOF and signature.

## Checks

`download.sh`, `build.sh` and `verify.sh` reject:

- `raw/X` `encoding-type` other than `csr_matrix`, `raw/X/data` that is not
  `H5T_IEEE_F32LE`, or filters other than deflate (optionally after shuffle);
- missing or duplicate chunks, or a nonzero filter mask;
- indptr not framing the data (`indptr[0]=0`, monotone, `indptr[-1]=nnz`,
  cell_count + 1 entries);
- `raw/X` shape other than (pinned cell_count, 21025), schema other than
  7.1.0, or a title other than the pinned one;
- mean nonzeros per cell outside 300-12,000;
- **any value that is non-finite, ≤ 0, non-integral or ≥ 2^24** (all integers
  below 2^24 are exact in float32);
- fewer than 1,000 distinct values.

`verify.sh` also re-decodes every tissue, compares bytes and sha256 (rejecting
duplicates), requires the minimum count to be exactly 1, re-derives
min/max/distinct/above-65535 counts from the stored float32 sample, and
checks the control cross-check, the index rows and the manifest totals.

## License

CC-BY-4.0. The CELLxGENE Discover Data Submission Policy (docs page
"Contribute and Publish Data", fetched and checked by `download.sh`) says:

> If I choose to publish this data publicly on CELLxGENE Discover, I
> understand that (1) anyone will be able to access it subject to a CC-BY 4.0
> license, meaning they can download, share, and use the data without
> restriction beyond providing attribution to the original data
> contributor(s) …

This is the same evidence as the accepted Kuppe recipe. Cite the Tabula Muris
Consortium (2020) and CZ CELLxGENE Discover.

## Novelty and caveats

- Same host as `cellxgene_kuppe_mi_visium_lognorm_expression_f32`, but a
  different collection (mouse ageing atlas, not human heart), a different
  assay (plate-based full-length Smart-seq2, not Visium spots) and a different
  layer and quantity: integer **raw** read counts in `raw/X`, not the
  continuous log-normalized `X`. The nearest count families sit at other
  widths: `tenx_chromium_3p_v3_filtered_umi_counts_u16` (small UMI counts)
  and `ncbi_geo_grch38_rnaseq_raw_counts_u32` (dense bulk per-sample gene
  vectors including zeros, integer encoding).
- **Width.** The values are integers stored as float32 by the CELLxGENE
  schema. They are kept as stored. They exceed 16 bits (maxima of 0.25M-8.5M
  in the build), so this is not a widened u16 stream. Re-encoding as uint32
  would be a local remap of the stored representation. `gate.py` warns that
  every scanned float is integral. That is expected here and is the stored
  schema dtype, not a widening this recipe performs.
- Strict v2 (`zlsim.py gate`) on the full 21-tissue build: not redundant, no
  sibling clones. Own ratio 3.77, top op `zl.tokenize_numeric_sorted`, mode
  share 14.3% (value 1). The nearest neighbour is `tr_train:air_no2` (fdist
  0.31, d_bf 0.39, c_top3 0.65). The nearest local family is
  `jrc_glofas_flood_hazard_rp100_water_depth_f32` (fdist 0.36, d_bf 0.12).
  An earlier 5-tissue probe also came back not redundant.
- Tissues differ only in cell composition. Assay, pipeline, unit (reads per
  gene per cell) and schema are the same throughout. Brain myeloid and brain
  non-myeloid cells are separate CELLxGENE datasets (separate sorts), and
  both are kept.
- Primary output is large (about 0.85 GB) because it takes every Smart-seq2
  tissue except the two the cap requires dropping.

## Files

`sources.tsv` (pinned tissues), `discover.sh` + `scripts/discover.py`
(source resolution), `download.sh`, `build.sh`, `verify.sh`,
`scripts/tms.py` (recipe tool), `scripts/h5ad_reader.py`,
`scripts/fetch_range.sh`, `scripts/selftest.py`.
