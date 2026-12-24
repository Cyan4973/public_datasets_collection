# 10x Genomics human scATAC / Multiome-ATAC fragment start coordinates (chr21, chr22), uint32

This recipe collects the native 0-based, Tn5-adjusted **start coordinate** of every
barcoded ATAC fragment that Cell Ranger called on chr21 and on chr22. It covers all 14
publicly reachable human 10x Genomics single-cell ATAC and Multiome datasets that were
processed with Cell Ranger ATAC 2.0.0/2.1.0 or Cell Ranger ARC 2.0.0 against
GRCh38-2020-A. Values stay in stored, coordinate-sorted order and are written as
little-endian uint32, one sample per dataset-chromosome block, 28 samples in all.

## Source and license

- CDN: `https://cf.10xgenomics.com/samples/{cell-arc/2.0.0,cell-atac/2.0.0,cell-atac/2.1.0}/<name>/<name>[_atac]_fragments.tsv.gz` and its `.tbi`.
- License: CC BY 4.0. Each of the 14 dataset pages says "This dataset is licensed under the
  Creative Commons Attribution 4.0 International (CC BY 4.0) license." and links the exact
  fragments URL. The live pages sit behind a browser checkpoint, so `download.sh` fetches
  pinned Wayback `id_` snapshots (`scripts/pages.tsv`) and treats the sentence, the CC link
  and the fragments URL as fatal checks. The accepted Xenium recipe uses the same approach.
- All 14 file headers give `reference_version=2020-A` with the same
  `reference_fasta_hash=b6f131840f9f337e7b858c3d1e89d7ce0321b243`.

| dataset | pipeline | chr21 rows | chr22 rows |
|---|---|---:|---:|
| pbmc_granulocyte_sorted_3k | ARC 2.0.0 | 505,295 | 1,064,383 |
| pbmc_granulocyte_sorted_10k | ARC 2.0.0 | 2,694,440 | 5,652,401 |
| pbmc_unsorted_3k | ARC 2.0.0 | 612,551 | 1,127,064 |
| pbmc_unsorted_10k | ARC 2.0.0 | 3,393,598 | 6,293,624 |
| human_brain_3k | ARC 2.0.0 | 1,904,198 | 3,342,662 |
| lymph_node_lymphoma_14k | ARC 2.0.0 | 3,366,488 | 5,119,116 |
| 10k_PBMC_Multiome_nextgem_Chromium_X | ARC 2.0.0 | 4,152,635 | 7,478,162 |
| 10k_PBMC_Multiome_nextgem_Chromium_Controller | ARC 2.0.0 | 4,174,689 | 7,479,830 |
| atac_pbmc_10k_nextgem | ATAC 2.0.0 | 2,414,655 | 4,492,903 |
| atac_pbmc_5k_nextgem | ATAC 2.0.0 | 1,094,702 | 2,137,082 |
| atac_pbmc_1k_nextgem | ATAC 2.0.0 | 225,768 | 450,689 |
| atac_pbmc_500_nextgem | ATAC 2.0.0 | 118,931 | 240,325 |
| 10k_pbmc_ATACv2_nextgem_Chromium_Controller | ATAC 2.1.0 | 2,874,886 | 5,705,463 |
| 10k_pbmc_ATACv2_nextgem_Chromium_X | ATAC 2.1.0 | 2,546,724 | 5,094,568 |

Row counts are the tabix meta pseudo-bin `n_mapped` values; build and verify both require
the decoded rows to match them. Total: 85,757,832 values, 343,031,328 bytes.

Excluded: mouse datasets and mixed human+mouse `atac_hgmm` sets (different coordinate
space); paths that return 403 (`cell-atac/2.0.0/*_v1`, `atac_v1_pbmc_*`,
`8k_human_brain_ATACv2`, the cell-arc 2.0.2 nuclei-isolation sets); ARC 1.0.0
reprocessings of the same libraries (duplicates); Cell Ranger ATAC 1.x outputs (older
pipeline and reference).

## Byte-range acquisition

The fragment files are 0.11-3.55 GB each and are never downloaded whole. Each file is
coordinate sorted and BGZF compressed, and chr22 directly follows chr21. The `.tbi` gives
each reference's first and one-past-last virtual offsets (`coffset << 16 | uoffset`).
`scripts/datasets.tsv` pins one byte span per file, from the chr21 start block to the end
of the block holding the chr22 end offset (its length comes from the block's BSIZE
field). The spans are 3.65-113.98 MB, 868,408,065 bytes in total. `download.sh` does the
following:

1. checks each object's total size and ETag against the pinned values,
2. fetches the `.tbi` and checks its size and MD5, then re-derives the span from it,
3. fetches the span with resumable range GETs (`--speed-limit/--speed-time`, no `--max-time`),
4. checks that the span tiles into whole BGZF blocks with valid CRC32/ISIZE and holds both
   chromosome offsets, and checks the span SHA-256 pinned in `scripts/datasets.tsv`
   (all 14 pinned from the first driver download, 2026-12-24; a mismatch is fatal). The
   values are also written to `logs/<id>/range_sha256.tsv`.

Expected download: about 887 MB (868.4 MB of spans, 14.6 MB of `.tbi`, 3.9 MB of pages).

## Conversion

`build.sh` (decoder A) walks the BGZF blocks itself and cuts the chr21 and chr22 record
blocks exactly at their tabix virtual offsets. It then splits rows on tab and requires
5 fields, the expected chromosome, `0 <= start < end <= chromosome length`, count >= 1,
a barcode ending in `-1`, non-decreasing starts, and a row count equal to `n_mapped`.
Column 2 is written as little-endian uint32.

`verify.sh` (decoder B) re-inflates each span independently with a standard gzip member
walk and takes its offsets from the meta pseudo-bin rather than the regular bins. It
parses rows with a regular expression that must cover every byte, then byte-compares the
result with each sample. It also checks index fields and SHA-256, sortedness, the
chromosome bounds (chr21 46,709,983 bp; chr22 50,818,468 bp), at least 100,000 values and
50,000 distinct starts per sample, a repeated-start fraction below 0.8, coverage of at
least half the chromosome, and the manifest totals.

`scripts/frag.py selftest` runs a synthetic BGZF+tabix file through both decoders. The
file has lines split across blocks, a chromosome end that falls exactly on a block
boundary (uoffset 0), and a corrupted block that must be rejected.

## Character of the data

The values are sorted genomic positions of about 5-50.8 million, so they use the three
low bytes of a uint32 (16 bits cannot hold them). Tn5 insertions pile up at accessible
chromatin: in the smallest dataset 28% (chr21) and 33% (chr22) of consecutive starts are
equal. Short gaps inside peaks mix with long jumps across closed chromatin and the
centromere-proximal gap.

The nearest local families are `fourdn_hct116_rad21aid_hic_pairs_positions_i32` (Hi-C
contact positions) and `ensemblplants_rel63_oryza_sativa_eva_vcf_variant_pos_u32` (sorted
VCF POS). Strict v2 (`zlsim.py gate`, 2026-12-24) returned verdict STRONG: not redundant, and no
sibling-clone, fill or interleave warnings. Own best ratio is 8.58 (top op `zl.range_pack`); the
production geomean is 8.32. The nearest neighbour is `macrostrat_unit_t_age_f32` at fdist 0.558
(threshold 0.15), then NVD publish times (0.570) and MusicNet note-onset indices (0.574). The
fourdn pos1/pos2, rice VCF POS and fourdn mcool bin2_id entries are in the 32-bit library, but
none is among the 10 nearest neighbours (all > 0.80). Putting chr21 and chr22 in one series
raised no clone flag.
