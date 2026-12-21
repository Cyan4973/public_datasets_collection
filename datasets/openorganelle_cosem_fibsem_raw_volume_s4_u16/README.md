# OpenOrganelle / Janelia COSEM FIB-SEM raw volumes, published level s4 (uint16)

Five whole Janelia enhanced FIB-SEM volumes of cultured cells from the COSEM
project, one sample per volume. Each sample is the source-published multiscale
level `s4` of the volume's N5 array `em/fibsem-uint16`. Values are native
uint16 SEM detector intensity. The cell signal spans about 14k-47k, with
per-volume nonzero medians of 17k-28k. 0 marks the zero-padded margins outside
the milled block.

| volume | cell type | s4 dims (x, y, z) | voxel (nm, x/y/z) | blocks | block bytes | sample bytes |
|---|---|---|---|---|---|---|
| jrc_hela-2 | HeLa | 750 x 100 x 398 | 64 / 64 / 83.84 | 168 (64^3) | 37,470,975 | 59,700,000 |
| jrc_hela-3 | HeLa | 775 x 62 x 750 | 64 / 64 / 51.84 | 156 (64^3) | 55,289,171 | 72,075,000 |
| jrc_jurkat-1 | Jurkat T cell | 625 x 187 x 535 | 64 / 64 / 55.04 | 270 (64^3) | 93,559,264 | 125,056,250 |
| jrc_macrophage-2 | macrophage | 625 x 125 x 692 | 64 / 64 / 53.76 | 220 (64^3) | 73,603,769 | 108,125,000 |
| jrc_sum159-1 | SUM159 breast cancer | 1000 x 175 x 477 | 64 / 64 / 72.96 | 110 (96^3) | 77,604,625 | 166,950,000 |
| **total** | | | | **924** | **337,527,804** | **531,906,250** |

Output: `samples/openorganelle_cosem_fibsem_raw_volume_s4_u16/cosem_fibsem_raw_intensity_s4_u16/<ds>__s4_z<Z>_y<Y>_x<X>.u16`,
raw little-endian uint16, C order (z slowest, x fastest), 265,953,125 values.

## Source and license

- Bucket: `https://janelia-cosem-datasets.s3.amazonaws.com/` (AWS Open Data,
  us-east-1, anonymous). Each volume `<ds>` has an N5 container `<ds>/<ds>.n5`.
  Its `em/fibsem-uint16` group is a pyramid with levels s0..s5; level sN is
  2^N mean-pooled from s0.
- License: the AWS Open Data Registry entry
  (`awslabs/open-data-registry/datasets/janelia-cosem.yaml`) states
  `License: CC-BY-4.0` for the resource "Raw FIB-SEM datasets and derived
  data." (`arn:aws:s3:::janelia-cosem-datasets`). `download.sh` re-fetches the
  YAML and fails if either line disappears.
- Cite: Heinrich et al., Nature 599, 141-146 (2021); Xu et al., eLife
  2017;6:e25916; and the registry entry.

## Why s4, and why these five volumes

- **Record.** s0 is about 240-690 GB per volume. s4 is a bounded pyramid level
  that the provider computed and published (16x mean-pooled), and it is used
  as-is. Nothing is downsampled, cropped or tiled locally. The precedent is
  `janelia_mouselight_wholebrain_2p_lowres_volume_u16`, which uses the
  published low-res octree level.
- **Population.** Of the 107 bucket prefixes, 11 hold an N5
  `em/fibsem-uint16` pyramid and none an N5 int16 one. I probed three interior
  s4 blocks per volume (2026-12-21) and found very different intensity
  regimes:

  | volume | nonzero p1 / median / p99 | distinct values (3 blocks) | decision |
  |---|---|---|---|
  | jrc_hela-2 | 14,446 / 28,110 / 31,742 | 10,895 | kept |
  | jrc_hela-3 | 14,915 / 21,586 / 25,171 | 13,891 | kept |
  | jrc_jurkat-1 | 20,767 / 22,196 / 25,844 | 7,894 | kept |
  | jrc_macrophage-2 | 22,111 / 23,771 / 25,246 | 6,658 | kept |
  | jrc_sum159-1 | 3,622 / 17,342 / 19,457 | 14,214 | kept |
  | jrc_ctl-id8-1 | 8,520 / 12,963 / 15,070 | 16,239 | excluded: mid band, and 347 MB at s4 |
  | jrc_mus-pancreas-1 | 7,036 / 8,708 / 11,137 | 7,285 | excluded: mid band, mouse tissue |
  | jrc_hela-h89-1 | 1,228 / 1,672 / 1,776 | 1,131 | excluded: low ~11-bit band |
  | jrc_hela-h89-2 | 1,405 / 1,801 / 1,908 | 744 | excluded: low ~11-bit band |
  | jrc_mus-pancreas-3 | 748 / 795 / 916 | 440 | excluded: low band (s4 metadata says 1.6 nm) |
  | jrc_cos7-11 | 215 / 227 / 510 | 332 | excluded: 0-510 |

  The five kept volumes are the original COSEM cultured-cell acquisitions. They
  share one high intensity band and 64 nm in-plane voxels at s4, so they form
  one compression regime. The low-band volumes would form a separate regime:
  their values never leave about 11 bits and they have about 1k distinct
  levels. Mixing them in would raise the sample count at the cost of
  homogeneity.
- The bucket also has about 22 zarr-only `fibsem-uint16` arrays (zarr v2
  zstd/blosc and zarr v3, e.g. fly brain, mouse cortex, heart). They are out of
  scope: they use a different container, and several are 0.9-6.8 GB at s4.
- Realized zero (padding) share per volume, from the built output: hela-2
  21.1%, hela-3 1.0%, jurkat-1 6.1%, macrophage-2 12.9%, sum159-1 34.8%. The
  build fails if any volume exceeds a 0.70 zero share. Realized per volume:
  max 40,405-61,461, nonzero median 17,742-27,844, and 28.7k-44.5k distinct
  values. Each s4 value is a source-computed mean over 16^3 s0 voxels, so the
  data is smoother than single-pass raw detector frames.

## Decode

N5 default-mode block: big-endian `u16 mode` (0), `u16 ndim` (3),
`3 x u32` block dims (x, y, z), then one gzip (RFC1952) stream of big-endian
uint16 voxels, x fastest. The N5 spec truncates edge blocks. The janelia-cosem
s4 writers instead store edge blocks at the full blockSize with zero padding
beyond the dataset bounds. This was seen on every edge block probed in all
five volumes. The decoder accepts either layout, crops to the in-bounds
region, and fails if any padding voxel is nonzero. That check also confirms
the axis order. Pure standard library: `gzip`/`zlib`, `struct`, `array`.

## Scripts

- `download.sh`: license YAML, then per volume `s4/attributes.json` and
  the S3 listing of `s4/` (pinned against `scripts/volumes.tsv`), then every
  listed block via `curl --parallel` in resumable rounds (per-block files,
  `--retry`, no whole-run `--max-time`). Only listed blocks are requested, so
  any HTTP error is a failure and is never read as an absent zero block.
  Each block is checked for size, ETag MD5, N5 header and gzip payload length.
- `build.sh`: synthetic self-test, re-validation of the download, then
  assembly and regime checks (zero share <= 0.70, modal share < 0.80,
  nonzero median in [15000, 32000], >= 4000 distinct values, no duplicates).
  Writes `index/<id>/samples.jsonl`, with min/max/median computed from the
  stored uint16 values, and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: independent re-decode (zlib `wbits=31`, struct unpack/repack).
  It compares every in-bounds row byte for byte, re-checks the padding,
  recomputes the statistics and regime rules, and checks sha256, the index,
  the sample directory and the manifest totals.
- `scripts/download_helper.py pins` regenerates the `volumes.tsv` pin lines
  from fetched listings.

## Caveats

- s4 is a mean-pooled published level, not the acquisition resolution. The
  values are block means of uint16 detector counts, still stored as uint16.
- In z the voxel spacing differs by volume (52-84 nm, from attributes.json);
  in-plane it is 64 nm for all five.
- Five samples is the minimum the criteria accept. The homogeneous N5 uint16
  population at this record definition has only these five.
