# OpenOrganelle COSEM ER CNN prediction volume s4 uint8 development

## Outcome

Accepted `openorganelle_cosem_er_cnn_prediction_volume_s4_u8`. It holds seven whole published COSEM organelle-segmentation network output volumes for the endoplasmic-reticulum class, one sample per Janelia enhanced FIB-SEM cultured-cell dataset. Each sample is the provider-published multiscale level `s4` of the dataset's N5 array `labels/er_pred`. The values are native uint8: the provider's 8-bit encoding of the network's tanh-squashed signed distance to the ER boundary.

This family is distinct from the two other recipes that read the bucket:
- `openorganelle_cosem_fibsem_raw_volume_s4_u16` keeps the raw SEM detector intensity.
- `janelia_cellmap_fibsem_organelle_groundtruth_labels_u8` keeps manual categorical class codes on small crops.

This recipe keeps the continuous model-output field over whole cells. The nearest concept in the corpus is the 2D histopathology CNN probability map (`idc_tcga_sbu_til_inceptionv4_fractional_probability_map_u8`). Strict v2 does not place the two close.

## Source and rights

- **Source:** AWS Open Data bucket `janelia-cosem-datasets` (us-east-1, anonymous HTTPS), objects `<ds>/<ds>.n5/labels/er_pred/s4/<ix>/<iy>/<iz>`.
- **Pins:** `scripts/volumes.tsv` holds the following per volume, from the listing snapshot of 2026-12-23:
  - N5 dimensions and blockSize
  - grid block count and listed block count
  - block byte total
  - SHA-256 of the sorted `ix/iy/iz<TAB>size<TAB>md5` listing

  Every block is checked against its listed size and single-part ETag MD5.
- **License:** CC BY 4.0. The AWS Open Data Registry YAML (`awslabs/open-data-registry/datasets/janelia-cosem.yaml`) states `License: CC-BY-4.0` for the resource "Raw FIB-SEM datasets and derived data.", ARN `arn:aws:s3:::janelia-cosem-datasets`. The er_pred arrays are derived data in that bucket. `download.sh` re-fetches the YAML and fails if the license line, the ARN or the description disappears.
- **Citation:** Heinrich et al., Nature 599, 141-146 (2021); Xu et al., eLife 2017;6:e25916; the registry entry.

## Shape and conversion

Each natural record is the complete published `s4` level of one dataset's er_pred array, 64 nm in-plane with z of 51.84-83.84 nm. s0 is 4096 times larger, about 0.12-1.1 TB per volume. s4 is used as published, with no local downsampling, cropping or tiling.

Decoding, per N5 default-mode block:
1. Parse the big-endian header: u16 mode = 0, u16 ndim = 3, then 3 x u32 dims.
2. Gunzip the RFC1952 payload to prod(dims) uint8, x fastest.
3. Copy each in-bounds x row into a zero-initialised C-order (z, y, x) volume.

Edge blocks are stored at full blockSize. Padding beyond the bounds must be zero and is dropped.

The 458 grid blocks absent from the listing (jrc_hela-bfa 37, jrc_cos7-11 421) are pinned and take the N5 fill value 0. Their share is recorded per sample: `absent_block_voxel_share` 0.043 and 0.135.

Volume selection: 11 of the 107 bucket prefixes publish `labels/er_pred/s4`. Four are excluded:
- **aic_desmosome-2 and aic_desmosome-3:** a separate Allen collaboration network run, with a second background floor at 5-6 in desmosome-3.
- **jrc_choroid-plexus-2:** a different histogram regime.
- **jrc_mus-liver:** blosc compression, mouse tissue, 2.8 GB at s4.

## Accepted output

| volume | shape (z, y, x) | blocks listed / grid | sample bytes | max | distinct | zero share | voxels > 127 |
|---|---|---|---|---|---|---|---|
| jrc_hela-1 | 948 x 125 x 1172 | 260 / 260 (96^3) | 138,882,000 | 235 | 236 | 0.8143 | 1,077,508 |
| jrc_hela-2 | 398 x 100 x 750 | 80 / 80 (96^3) | 29,850,000 | 223 | 221 | 0.4109 | 269,110 |
| jrc_hela-3 | 750 x 63 x 775 | 72 / 72 (96^3) | 36,618,750 | 204 | 205 | 0.7088 | 243,708 |
| jrc_hela-bfa | 806 x 75 x 1015 | 379 / 416 (64^3) | 61,356,750 | 248 | 244 | 0.8288 | 546,607 |
| jrc_jurkat-1 | 535 x 188 x 625 | 84 / 84 (96^3) | 62,862,500 | 209 | 209 | 0.8138 | 731,359 |
| jrc_macrophage-2 | 693 x 125 x 625 | 112 / 112 (96^3) | 54,140,625 | 212 | 206 | 0.8280 | 648,271 |
| jrc_cos7-11 | 1583 x 150 x 1093 | 929 / 1350 (64^3) | 259,532,850 | 214 | 212 | 0.9153 | 862,598 |

- Primary samples: 7
- Primary values: 643,243,475
- Primary bytes: 643,243,475
- Median sample: 61,356,750 values
- Downloaded block bytes: 85,021,057 (1,916 blocks); download directory 85,513,843 bytes
- Zero share overall: 83.3%, with about 107.5M nonzero voxels
- Strict v2: OK.
  - best_bf 4.6215, top op `zl.sparse_num`, gap_pct +0.08.
  - Nearest family `sevir_vil_storm_event_cube_u8` (fdist 0.323, d_bf 0.445, c_top3 0.468).
  - No redundant, sibling-clone or interleave warnings.
  - Fill warning: sampled mode share 0.946 at 0, justified below.

## Judge checks

- **Gate:** `gate.py staging/openorganelle_cosem_er_cnn_prediction_volume_s4_u8` passed with no warnings.
- **verify.sh**, re-run by the judge, passed. It independently re-decodes all 1,916 blocks (zlib wbits=31 with its own header parse and grid walk) and compares every in-bounds row with the samples. It also checks zero padding and zero absent-block regions, and recomputes the statistics, sha256, index and manifest totals. `build.sh` reads only local files.
- **Byte inspection** (stdlib, from `/tmp/autocollect/<id>/`):
  - Histograms are a 0 floor with smoothly decaying low values and plateaus up to 204-248. H0 is 0.93-3.60 bits and nonzero entropy 4.45-6.53 bits.
  - ASCII renders show intact cells: mid-y x-z planes of hela-2, hela-3 and cos7-11, and an x-y plane of jurkat-1. In hela-3 the zero nucleus is ringed by nuclear-envelope ER. That confirms the axis order and strides.
  - Lag-1 |dx| at block seams (2.54-3.65) matches the block interiors (2.55-3.52).
- **Fill warning:** justified from the source.
  - 0 is the network's saturated "farther from ER than the distance range" output. It covers resin, the nucleus interior and non-ER cytoplasm, so it is not NoData.
  - The 458 absent blocks are genuinely empty. Their present neighbours' adjacent faces are 99.99% zero on average, with at most 2% nonzero and a max value of 23.
  - Precedent: the moseq depth-video and DWD snow-depth fill justifications. The GHSL BUILT-S rejection differs: it rested on a screener requirement specific to that candidate, and its zeros included ocean coding.
- **Homogeneity:** one product, one encoding, one writer family. The background floor varies by volume (hela-2 cytoplasm at 3-4, hela-3 at 6-8, about 0 in the other five), as does z spacing (52-84 nm). The judge accepts both as within-family calibration variation. The er_pred group and s0 attributes record no per-volume network provenance.
- **Rights:** the judge opened the fetched registry YAML and confirmed `License: CC-BY-4.0` together with the bucket ARN and the "derived data" resource description. No credential patterns appear in any script.
- **Novelty:**
  - `novelty.py --terms`: only the accepted raw-EM and ground-truth families from this bucket. Nothing downstream.
  - `--type/--instrument/--archive`: 0/0/0.
  - `--url` crashes on an unrelated malformed recipe URL (a tooling bug), so the judge grepped the manifests instead. No recipe reads any `labels/*_pred` array.
  - Labelled `new_quantity`.
- **Volume:** the 7 samples are the whole homogeneous er_pred/s4 population. That is above the soft minimum of about 5, and the source offers no larger population. The 643 MB total is under the cap and well above the downstream sub-sample size.
