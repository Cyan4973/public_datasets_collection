# tenx_chromium_3p_v3_filtered_umi_counts_u16

This recipe collects native integer UMI counts from Cell Ranger's
`filtered_feature_bc_matrix` for 22 public 10x Genomics Chromium Single Cell 3'
v3/v3.1 libraries, licensed CC BY 4.0. It keeps the Gene Expression features
only and stores the counts as little-endian uint16, one sample per library.

## Material

- Assay: Chromium Single Cell 3' Gene Expression, v3 or v3.1 (Next GEM)
  chemistry, standard throughput, whole cells, `cellranger count`.
- Quantity: the number of UMI-deduplicated cDNA molecules assigned to one gene
  in one called cell. Only nonzero entries of the sparse matrix are present
  upstream, and only those are emitted.
- Processing: Cell Ranger 3.0.0 (9 libraries), 3.0.2 (6), 4.0.0 (4) and 6.0.0
  (3). Intronic reads were not counted in any of these versions; Cell Ranger
  7.0 changed that default, so 7.x libraries are excluded. The index records
  the directory version and the matrix `%metadata_json` software_version of
  each sample.
- Tissues: human PBMC (10 libraries), E18 mouse brain (5) and heart (2), human
  MALT lymphoma, Hodgkin's lymphoma, glioblastoma (2) and invasive ductal
  breast carcinoma.

| library | Cell Ranger | tissue |
|---|---|---|
| heart_1k_v3, heart_10k_v3 | 3.0.0 | E18 mouse heart |
| neuron_1k_v3, neuron_10k_v3 | 3.0.0 | E18 mouse brain |
| pbmc_1k_v3, pbmc_10k_v3 | 3.0.0 | human PBMC |
| pbmc_1k_protein_v3, pbmc_10k_protein_v3 | 3.0.0 | human PBMC (+TotalSeq-B, dropped) |
| malt_10k_protein_v3 | 3.0.0 | human MALT tumour (+antibodies, dropped) |
| 5k_neuron_v3, 5k_neuron_v3_nextgem | 3.0.2 | E18 mouse brain |
| 5k_pbmc_v3, 5k_pbmc_v3_nextgem | 3.0.2 | human PBMC |
| 5k_pbmc_protein_v3, 5k_pbmc_protein_v3_nextgem | 3.0.2 | human PBMC (+antibodies, dropped) |
| Parent_NGSC3_DI_HodgkinsLymphoma | 4.0.0 | Hodgkin's lymphoma DTCs |
| Parent_SC3v3_Human_Glioblastoma | 4.0.0 | glioblastoma |
| SC3_v3_NextGem_DI_Neuron_10K | 4.0.0 | E18 mouse brain |
| SC3_v3_NextGem_DI_PBMC_CSP_1K | 4.0.0 | human PBMC (+antibodies, dropped) |
| 1k_PBMCs_TotalSeq_B_3p | 6.0.0 | human PBMC (+TotalSeq-B, dropped) |
| Brain_Tumor_3p | 6.0.0 | glioblastoma (sorted) |
| Breast_Cancer_3p | 6.0.0 | breast IDC (sorted) |

The following are out of scope because they are different regimes or
pipelines: raw (unfiltered) matrices, 5', multiome, v2 chemistry, LT/HT kits,
nuclei, CellPlex/`cellranger multi` per-sample outputs (for example the 20k
NSCLC set), human/mouse barnyard mixtures, CRISPR screens and 7.x (intron)
processing. Single-indexed twins of the dual-indexed 4.0.0 libraries, and the
3.1.0 re-analysis of 5k_pbmc_protein_v3, are skipped as duplicates. Three
large PBMC libraries (Parent_NGSC3_DI_PBMC, SC3_v3_NextGem_DI_PBMC_10K and
10k_PBMCs_TotalSeq_B_3p) were dropped to keep the download near 1 GB without
losing tissue diversity. The two Cell Ranger 6.1.0 libraries proposed on the
candidate card (10k_PBMC_3p_nextgem_Chromium_X and
10k_PBMC_3p_nextgem_Chromium_Controller) are also left out: both are further
10k PBMC libraries, so they would add download volume and PBMC
over-representation (already 10 of 22) without a new tissue.

## Conversion

1. `tarfile` opens `<lib>_filtered_feature_bc_matrix.tar.gz`, which holds
   `filtered_feature_bc_matrix/{matrix.mtx.gz, features.tsv.gz, barcodes.tsv.gz}`.
2. Column 3 of `features.tsv.gz` (feature_type) gives a mask of the
   `Gene Expression` rows. Antibody Capture rows are dropped.
3. `matrix.mtx.gz` is streamed. The header must be
   `%%MatrixMarket matrix coordinate integer general`. `%` lines are skipped,
   and the dims line must equal (#features, #barcodes, nnz).
4. For each `row col value` entry whose row is a gene, the build asserts
   `1 <= value <= 65535` and fails rather than clipping. It writes `<u2`.
   Column indices must be non-decreasing, and the total entry count must
   equal the header nnz.
5. Values stay in the stored Matrix Market order, never re-sorted:
   column-major by cell barcode. Within each cell, the 10 Gene-Expression-only
   Cell Ranger 3.0.0/3.0.2 libraries (heart, neuron and pbmc 1k/10k, and the
   5k neuron/pbmc v3 and nextgem pairs) list gene rows in descending order, and
   the 12 others (all `*_protein_v3` libraries and all 4.0.0 and 6.0.0
   libraries) in ascending order. Build and verify each derive the direction
   per library, fail on any non-monotonic or duplicate row within a cell or on
   a library that mixes directions, and the index records it as
   `within_cell_row_order`. One library matrix is one sample and is not split
   into cells. No gene index or cell pointer is emitted (there
   are no auxiliary series).

Output: `samples/<id>/chromium_3p_gex_umi_count_u16/<library>.u16`, plus
`index/<id>/samples.jsonl`. Index min, max and distinct counts are computed
from the stored uint16 values.

Realized build: 22 samples, 281,009,859 values, 562,019,718 bytes. Per
library: 1.40 M to 37.3 M values, 50-69% ones, maxima 1,415 to 26,207 and
491 to 3,849 distinct values.

## Relation to existing families

- `ncbi_geo_grch38_rnaseq_raw_counts_u32`: bulk RNA-seq read counts, written
  as dense per-sample vectors over a fixed 39,376-gene order (zeros included,
  large magnitudes, uint32). This recipe instead holds single-cell UMI
  (deduplicated molecule) counts: only the nonzero entries of a sparse
  cell-by-gene matrix, mostly 1-3, uint16.
- `cellxgene_kuppe_mi_visium_lognorm_expression_f32`: log-normalized float
  spatial expression. It is not raw integer counts.
- `tenx_xenium_v1_transcript_qv_f32`: per-transcript quality scores from the
  same vendor. That is a different quantity.

## License

Every dataset page carries the sentence "This dataset is licensed under the
Creative Commons Attribution 4.0 International (CC BY 4.0) license." The live
10x site sits behind a browser checkpoint, so `download.sh` fetches the pinned
raw Wayback snapshots listed in `scripts/pages.tsv`. It then requires, on each
page, the sentence (after stripping inline `<style>` blocks), the CC BY 4.0
link, the exact tarball URL of the library, and `Cell Ranger <version>`.

## Verification

`verify.sh` re-derives every sample along an independent path: streaming tar
(`r|gz`), zlib inflation of the matrix, a text parse of the features file,
set-based row filtering and `int.to_bytes` packing. It compares the result
byte for byte, and also checks:

- the SHA-256 of each sample and its source tarball (against the pinned value);
- the within-cell row direction, derived independently and compared with the
  index;
- that kept plus dropped entries equal nnz;
- the index statistics;
- the fraction of ones is below 0.80, there are at least 100 distinct values,
  and each library has at least 100,000 values;
- that no two libraries share the same leading content;
- the manifest totals.

## Scripts

- `scripts/libraries.tsv`: library id, Cell Ranger directory version, page
  slug, size, ETag, and SHA-256 (pinned for all 22 objects; enforced by
  download.sh, build and verify).
- `scripts/pages.tsv`: Wayback timestamp and SHA-256 of each page snapshot.
- `scripts/tenx_umi.py`: check-pages, check-tar, build, verify and selftest
  (a synthetic tarball with antibody rows and with bad values, bad nnz and
  zeros).
