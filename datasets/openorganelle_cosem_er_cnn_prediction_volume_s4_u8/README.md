# OpenOrganelle / Janelia COSEM ER network prediction volumes, published level s4 (uint8)

Seven whole published COSEM organelle-segmentation network output volumes for
the endoplasmic reticulum (ER) class, one sample per Janelia enhanced FIB-SEM
cultured-cell dataset. Each sample is the source-published multiscale level
`s4` of the dataset's N5 array `labels/er_pred`. Each value is the stored
uint8 network prediction, which is the provider's 8-bit encoding of the
network's tanh-squashed signed distance to the ER boundary. 0 means farther
outside the ER than the saturated distance range. Values rise smoothly across
the ER membrane to about 200-250 inside the reticular network. After the
pyramid downsampling no voxel reaches 255.

Representation: `derived_operational_numeric`. This is a pinned, published
model output, stored by the provider as uint8 and served by OpenOrganelle. It
is not a local transform: the voxels are emitted exactly as stored.

| volume | cell type | s4 dims (x, y, z) | voxel z (nm) | blocks listed / grid | block bytes | sample bytes |
|---|---|---|---|---|---|---|
| jrc_hela-1 | HeLa | 1172 x 125 x 948 | 64 | 260 / 260 (96^3) | 21,350,996 | 138,882,000 |
| jrc_hela-2 | HeLa | 750 x 100 x 398 | 83.84 | 80 / 80 (96^3) | 6,666,380 | 29,850,000 |
| jrc_hela-3 | HeLa | 775 x 63 x 750 | 51.84 | 72 / 72 (96^3) | 7,873,172 | 36,618,750 |
| jrc_hela-bfa | HeLa + brefeldin A | 1015 x 75 x 806 | 64 | 379 / 416 (64^3) | 9,230,685 | 61,356,750 |
| jrc_jurkat-1 | Jurkat T cell | 625 x 188 x 535 | 55.04 | 84 / 84 (96^3) | 10,871,066 | 62,862,500 |
| jrc_macrophage-2 | macrophage | 625 x 125 x 693 | 53.76 | 112 / 112 (96^3) | 8,511,238 | 54,140,625 |
| jrc_cos7-11 | COS-7 | 1093 x 150 x 1583 | 64 | 929 / 1350 (64^3) | 20,517,520 | 259,532,850 |
| **total** | | | | **1,916 / 2,374** | **85,021,057** | **643,243,475** |

In-plane voxels are 64 nm for all seven volumes. Output:
`samples/openorganelle_cosem_er_cnn_prediction_volume_s4_u8/cosem_er_pred_s4_u8/<ds>__er_pred_s4_z<Z>_y<Y>_x<X>.u8`,
raw uint8, C order (z slowest, x fastest).

## Source and license

- Bucket: `https://janelia-cosem-datasets.s3.amazonaws.com/` (AWS Open Data,
  us-east-1, anonymous). Each dataset `<ds>` has an N5 container
  `<ds>/<ds>.n5`. Its `labels/<class>_pred` groups hold the COSEM network
  predictions (er, mito, nucleus, golgi, ...) as pyramids. Level `sN` is
  2^N downsampled from the 4 nm s0.
- License: the AWS Open Data Registry entry
  (`awslabs/open-data-registry/datasets/janelia-cosem.yaml`) states
  `License: CC-BY-4.0` for the resource "Raw FIB-SEM datasets and derived
  data." (`arn:aws:s3:::janelia-cosem-datasets`). `download.sh` re-fetches the
  YAML and fails if the license line, the ARN or the description disappears.
  The same evidence covers the accepted
  `openorganelle_cosem_fibsem_raw_volume_s4_u16` and
  `janelia_cellmap_fibsem_organelle_groundtruth_labels_u8`.
- Cite: Heinrich et al., Nature 599, 141-146 (2021); Xu et al., eLife
  2017;6:e25916; and the registry entry.

## Novelty relative to the same bucket

- `openorganelle_cosem_fibsem_raw_volume_s4_u16`: raw SEM detector intensity
  (u16) from the same acquisitions. This recipe instead carries the network
  output field, a different quantity at a different width.
- `janelia_cellmap_fibsem_organelle_groundtruth_labels_u8`: manual
  categorical class IDs on small crops. Here the values are continuous
  ordinal distance or confidence values over whole cells.
- No accepted recipe, draft or registry row uses any `labels/*_pred` array.
- Strict v2 gate on the full 7-volume build (2026-12-23): verdict OK, no
  redundant series, no sibling clones. Best bruteforce ratio 4.62 with
  `zl.sparse_num` as the top operation, production gap +0.08%. Nearest
  families: `sevir_vil_storm_event_cube_u8` (fdist 0.32, d_bf 0.44),
  `cassini_radar_bidr_sigma0_db_u8` (fdist 0.33, d_bf 0.55) and
  `narratives_freesurfer_t1_u8` (fdist 0.33, d_bf 0.086, c_top3 0.090). The
  last is the closest in compressibility, but its feature distance is more
  than twice the clone threshold of 0.15. Fill warning: the sampled mode
  share is 0.946 at value 0 (see Fill below). An earlier run on 4 probe
  volumes gave the same verdict and the same neighbours.

## Population and homogeneity

Of the 107 bucket prefixes, 11 publish `labels/er_pred/s4`. I probed eight
random blocks of each candidate on 2026-12-23:

| volume | 0 share | share of values 0-31 | H0 (bits) | decision |
|---|---|---|---|---|
| jrc_hela-1 | 0.895 | 0.957 | 1.16 | kept |
| jrc_hela-2 | 0.718 | 0.962 | 2.11 | kept |
| jrc_hela-3 | 0.808 | 0.966 | 1.76 | kept |
| jrc_hela-bfa | 0.843 | 0.918 | 1.71 | kept |
| jrc_jurkat-1 | 0.840 | 0.930 | 1.68 | kept |
| jrc_macrophage-2 | 0.961 | 0.988 | 0.47 | kept |
| jrc_cos7-11 | 0.909 | 0.970 | 0.99 | kept |
| aic_desmosome-2 | 0.775 | 0.896 | 2.27 | excluded: separate Allen collaboration network run (iteration 800000, different raw normalisation) |
| aic_desmosome-3 | 0.425 | 0.939 | 3.08 | excluded: separate run (iteration 625000, foreground-masked), second background floor at 5-6 (36.6%) |
| jrc_choroid-plexus-2 | 0.316 | 0.624 | 5.27 | excluded: different regime, 34% in 32-127, poorly compressible (36.5 MB of gzip for 49 M voxels) |
| jrc_mus-liver | - | - | - | excluded: blosc/zstd N5, tissue, 2.8 GB at s4 |

The seven kept volumes are the Janelia COSEM cultured-cell datasets. They
share one network family, one uint8 encoding, gzip N5 storage and 64 nm
in-plane voxels at s4. aic_desmosome-2 looks statistically close, but it
comes from a different network run, so it stays out rather than raising the
count from 7 to 8. The other prediction classes are not collected: they are
different regimes. nucleus_pred is mostly at the plateau and mito_pred is
96% near zero.

## Fill (a single value at 80% or more)

ER is a thin reticular network, so most of a whole cell (and the resin around
it) lies farther from any ER than the network's saturated distance range, and
its prediction is 0. Whole-volume 0 shares in the full build (2026-12-23):
hela-1 81.4%, hela-2 41.1%, hela-3 70.9%, hela-bfa 82.9% (4.3% of its voxels
are in absent blocks), jurkat-1 81.4%, macrophage-2 82.8%, cos7-11 91.5%
(13.5% of its voxels are in the 421 of 1350 absent grid blocks, all N5 fill
0). Overall 83.3% of the 643,243,475 voxels are 0, so five of seven volumes
are above the 80% single-value line; Strict v2 flags a fill warning (sampled
mode share 0.946 at value 0).
This sparsity belongs to the quantity itself, not to padding. Following the
collect-not-prepare rule, the volumes are not cropped. The signal is the
smooth gradient and plateau structure around the ER: in the seven built volumes,
between 244k and 1.08M voxels per volume exceed 127 (4.38M total), and there
are 205-244 distinct values per volume. The build rejects a volume with nonzero share < 0.02,
< 100 distinct values, max < 128 or < 1000 voxels > 127.

## Decode

An N5 default-mode block is a big-endian `u16 mode` (0), a `u16 ndim` (3),
`3 x u32` block dims (x, y, z), then one gzip (RFC1952) stream of uint8
voxels with x fastest. blockSize and dimensions are read from each volume's
`s4/attributes.json` and pinned, never hard-coded (96^3 or 64^3). Edge
blocks are stored at the full blockSize with zero padding, which I confirmed
on a hela-2 corner block. The decoder accepts either padded or truncated edge
blocks, crops to the in-bounds region and fails on nonzero padding. Blocks
absent from the S3 listing take the N5 fill value 0. Their counts are pinned
(hela-bfa 37, cos7-11 421) and recorded per sample (`absent_blocks`,
`absent_block_voxel_share`). The decoder is pure standard library (`gzip`,
`zlib`, `struct`).

## Scripts

- `download.sh` fetches the license YAML, then per volume `s4/attributes.json`
  and every page of the S3 listing. It follows continuation tokens via
  `curl --get --data-urlencode`; at max-keys=400 the cos7-11 listing took
  3 pages and gave the identical pin. Listings are pinned against
  `scripts/volumes.tsv`. Every listed block is then fetched with
  `curl --parallel` in resumable rounds and checked for size, ETag MD5, N5
  header and gzip payload length.
- `build.sh` runs the synthetic self-test, re-validates the download, then
  assembles each volume and applies the degeneracy checks. It writes the
  index (min/max/median/mode/zero share from the stored bytes) and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh` re-decodes independently (zlib `wbits=31`, its own grid walk).
  It compares every in-bounds row byte for byte, checks that padding and the
  regions of absent blocks are zero, recomputes statistics and degeneracy
  rules, and checks sha256, the index, the sample directory and the manifest
  totals.
- `scripts/download_helper.py pins --download-dir <dir> --datasets ...`
  regenerates the `volumes.tsv` pin lines from fetched listings.

## Caveats

- This is a derived model output, not a measurement. It is a stable published
  artifact, used because a network prediction field is a distinct compression
  regime: sparse, smooth, bimodal floor plus plateau.
- s4 is a downsampled published level, not the network's native 4 nm output.
- The z spacing differs by volume (52-84 nm). In-plane it is 64 nm for all
  seven.
- Seven samples is a small count, but it is all of the homogeneous population
  at this record definition.
