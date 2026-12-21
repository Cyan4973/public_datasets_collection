# OpenOrganelle COSEM FIB-SEM raw volume s4 uint16 development

## Outcome

Accepted `openorganelle_cosem_fibsem_raw_volume_s4_u16`. It holds five whole Janelia enhanced FIB-SEM volumes of cultured cells from the COSEM project, one sample per volume. Each sample is the provider-published multiscale level `s4` of the volume's N5 array `em/fibsem-uint16`, stored as native uint16 SEM electron-detector intensity.

This family is distinct from `janelia_cellmap_fibsem_organelle_groundtruth_labels_u8`, the only other recipe that reads this bucket. That recipe keeps expert manual organelle class codes (u8); this one keeps the detector intensities themselves. Its nearest modality neighbour, `empiar_10994_sbfsem_bsed_slices_u16`, is serial block-face SEM (Gatan 3View) as raw 2D frames. This recipe is FIB-SEM, as near-isotropic 3D mean-pooled volumes. Strict v2 does not place the two close.

## Source and rights

- Source: AWS Open Data bucket `janelia-cosem-datasets` (us-east-1, anonymous HTTPS), objects `<ds>/<ds>.n5/em/fibsem-uint16/s4/<ix>/<iy>/<iz>`
- Pins: `scripts/volumes.tsv` holds per volume the N5 dimensions, blockSize, block count, block byte total and the SHA-256 of the sorted `ix/iy/iz<TAB>size<TAB>md5` listing (snapshot 2026-12-21). Every block is checked against its listed size and single-part ETag MD5.
- License: CC BY 4.0. The AWS Open Data Registry YAML (`awslabs/open-data-registry/datasets/janelia-cosem.yaml`) states `License: CC-BY-4.0`, with resource "Raw FIB-SEM datasets and derived data." and ARN `arn:aws:s3:::janelia-cosem-datasets`. `download.sh` re-fetches the YAML and fails if either line disappears.
- Citation: Heinrich et al., Nature 599, 141-146 (2021); Xu et al., eLife 2017;6:e25916; the registry entry.

## Shape and conversion

Each natural record is the complete published `s4` level of one volume. s0 is about 240-690 GB per volume. s4 is the provider's own 16x mean-pooled level, used as-is with no local downsampling; precedent is `janelia_mouselight_wholebrain_2p_lowres_volume_u16`.

Decoding, per N5 default-mode block:
- Parse the big-endian header: u16 mode = 0, u16 ndim = 3, then 3 x u32 dims.
- Gunzip the RFC1952 payload to big-endian uint16, x fastest.
- Byteswap to little-endian.
- Copy each in-bounds x row into a C-order (z, y, x) volume.

The janelia-cosem writers store edge blocks at full blockSize. Voxels beyond the dataset bounds are dropped and must be zero, which also confirms the axis order. Absent blocks are fatal, because the pins list every block of the grid.

Zero (`0`) is the provider's stored margin outside the milled, registered block and is kept as stored. Realized zero share per volume is 1.0-34.8%.

Volume selection: 11 of the 107 bucket prefixes hold an N5 `em/fibsem-uint16` pyramid. Five share one high intensity band and are kept. Six are excluded as different intensity regimes:
- jrc_hela-h89-1, jrc_hela-h89-2: about 11-bit band.
- jrc_mus-pancreas-3: median about 0.8k.
- jrc_cos7-11: values 0-510.
- jrc_mus-pancreas-1: median about 8.7k.
- jrc_ctl-id8-1: median about 13k.

The roughly 22 zarr-only fibsem-uint16 arrays are out of scope.

## Accepted output

| volume | shape (z, y, x) | blocks | sample bytes | max | nonzero median | distinct | zero share |
|---|---|---|---|---|---|---|---|
| jrc_hela-2 | 398 x 100 x 750 | 168 (64^3) | 59,700,000 | 44,684 | 27,844 | 36,893 | 0.2111 |
| jrc_hela-3 | 750 x 62 x 775 | 156 (64^3) | 72,075,000 | 46,863 | 21,689 | 28,681 | 0.0103 |
| jrc_jurkat-1 | 535 x 187 x 625 | 270 (64^3) | 125,056,250 | 41,969 | 22,216 | 32,843 | 0.0607 |
| jrc_macrophage-2 | 692 x 125 x 625 | 220 (64^3) | 108,125,000 | 61,461 | 23,432 | 44,531 | 0.1285 |
| jrc_sum159-1 | 477 x 175 x 1000 | 110 (96^3) | 166,950,000 | 40,405 | 17,742 | 30,776 | 0.3483 |

- Primary samples: 5
- Primary values: 265,953,125
- Primary bytes: 531,906,250
- Median sample: 54,062,500 values
- Downloaded block bytes: 337,527,804 (924 blocks); download directory 337,772,667 bytes
- Min value: 0 in every volume (the margin value)
- Modal value: 0 in every volume; mode share equals zero share, at most 0.348
- Strict v2: STRONG. Nearest family `nasa_heliocloud_sdo_hmi_dopplergram_i16` (fdist 0.4286, d_bf 0.258, c_top3 0.269). best_bf 1.5569, top op `zl.range_pack`, gap_pct -0.73. No redundant, sibling-clone, fill or interleave warnings.

## Judge checks

- `gate.py staging/openorganelle_cosem_fibsem_raw_volume_s4_u16`: PASS, no warnings.
- `verify.sh` re-run by the judge: PASS. It independently re-decodes all 924 blocks (zlib wbits=31 plus struct), compares every in-bounds row with the samples, re-checks zero padding, and recomputes the statistics, sha256, index and manifest totals. `build.sh` and its Python have no network access.
- Byte inspection with stdlib `array`, from `/tmp/autocollect/<id>/`:
  - Low-nibble histogram is flat: full 16-bit precision, no widening.
  - Lag-1 |d| medians are 33-112 on each of x, y and z against signal levels of 17k-28k, consistent with correctly assembled near-isotropic volumes.
  - Zeros form only contiguous slanted margins (0 isolated zeros among about 4.2M sampled).
  - Mid-y sections of jurkat-1, macrophage-2 and sum159-1 (the 96^3 block-size volume), rendered to PNG, show intact cells with nuclei, mitochondria and membranes.
- Conversion: the attributes.json translate offsets (30 nm in-plane, 39.3 nm z for hela-2) match windowed 16x averaging of the 4 nm and 5.24 nm s0 grid. This supports the published mean-pooled pyramid claim; the values are stored source voxels, not a local remap.
- Rights: the judge opened the fetched registry YAML and confirmed that `License: CC-BY-4.0` and the bucket ARN cover the exact objects. No credential patterns in any script.
- Novelty:
  - `novelty.py --terms`: no raw FIB-SEM intensity family at any width, locally or downstream.
  - `--type sem_bse_image`: the EMPIAR SBF-SEM families only; same instrument line 0, same archive 0.
  - `--url` crashes on an unrelated malformed recipe URL (a tooling bug), so URL overlap was grepped instead: no recipe reads `em/fibsem-uint16`.
  - Labelled `new_source`: new instrument line and archive for a modality already present at 16 bits.
- Volume: 5 samples is the soft minimum. Accepted because these five are the whole homogeneous N5 high-band population, every sample is a large whole natural volume, and the total (532 MB) is well above the downstream sub-sample size.
