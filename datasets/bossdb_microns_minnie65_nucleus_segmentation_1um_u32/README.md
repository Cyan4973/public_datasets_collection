# MICrONS minnie65 nucleus segmentation, 1024x1024x640 nm, uint32 nucleus IDs

This recipe collects the voxel label volume of the automated **nucleus**
segmentation of the IARPA MICrONS Cortical mm^3 dataset. The minnie65 portion
is mouse visual cortex imaged by serial-section TEM. The layer is the BossDB
open-data `nuclei` Neuroglancer precomputed layer at its coarsest published
pyramid level, 1024x1024x640 nm. Each sample is one complete z-section of
1536 x 1024 native uint32 nucleus segment IDs, x fastest then y, little-endian.
0 means background (no nucleus).

## Source and version

- Layer: `precomputed://https://bossdb-open-data.s3.amazonaws.com/iarpa_microns/minnie/minnie65/nuclei`.
  The MICrONS Explorer data inventory (https://www.microns-explorer.org/cortical-mm3)
  lists this exact AWS path under "Nucleus Segmentation ... minnie65".
- `nuclei/info`: 2,496 B, SHA-256 pinned. `data_type` is uint32. The
  `1024_1024_640` scale has size [1536,1024,816], voxel_offset [187,236,926],
  512x512x64 chunks, compressed_segmentation with 8x8x8 blocks, and no sharding.
- `nuclei/1024_1024_640/*`: 78 objects, 16,608,273 B in total, which is the
  full 3x2x13 grid. Each is pinned by size and MD5 in `scripts/chunks.tsv`;
  for these single-part objects the MD5 is the S3 ETag. `discover.sh`
  documents the one-page bucket listing that produced the table. Keys are in
  absolute voxel coordinates, e.g. `1211-1723_236-748_1182-1246`. Objects are
  `Last-Modified` 2021-07-23.
- The objects are served with `Content-Encoding: gzip`. `download.sh` runs
  curl without `--compressed`, so the stored gzip bytes are kept and match the
  pinned MD5. If anything decompressed them in transit, the size check would
  fail. Python gunzips them at validate/build/verify time.
- Excluded: the four finer scales (64..512 nm), the `nuclei-sharded` mirror,
  meshes, the minnie35 nucleus layer, and the `seg` neuron segmentation. The
  `seg` layer is already collected as
  `bossdb_microns_minnie65_static_segmentation_2um_u64` and is not re-sliced
  here.

## License

The MICrONS Explorer Terms of Use (https://www.microns-explorer.org/terms-and-conditions)
say: "We are making all the material on this website available under the
Creative Commons Attribution 4.0 International Public Licence". The full CC BY
4.0 legal code follows on the same page. `download.sh` fetches the page and
fails if that sentence is gone. Credit the **MICrONS Consortium** (Nature 640,
435-447, 2025) and follow the MICrONS Citation Policy.

## Decode

The decoder is `scripts/microns_nuclei.py`. It uses only the standard library.

1. The chunk grid and keys are derived from info (`voxel_offset + g*chunk`,
   clipped to `size`), and the result must equal the pinned table. x and y fill
   exactly (1536 = 3x512, 1024 = 2x512). Only the last z-layer is clipped
   (816 = 12x64 + 48).
2. compressed_segmentation, uint32, one channel. `word0` is the channel offset
   and must be 1. Each block has 2 header words: a 24-bit lookup-table offset
   with an 8-bit encoded width in {0,1,2,4,8,16,32}, then the encoded-values
   offset. Indices are packed LSB-first, x then y then z within the full 8^3
   block. Lookup-table entries are one uint32 word each.
3. Only the selected planes are decoded. Within a block, plane `zz` occupies
   64 consecutive indices, which is `2*bits` whole words at word offset
   `zz*2*bits`. The builder reads just that slice of each block
   (about 0.1 s per section).
4. `validate`, run by `download.sh`, checks every chunk: it must gunzip, have
   channel offset 1, use legal widths, and keep every reference in range. The
   first data word must be exactly `1 + 2*nblocks` for the clipped geometry;
   this is how the 48-deep edge chunks were confirmed (24,576 blocks, not
   32,768). It also decodes two probe sections.

The `selftest`, run by `build.sh`, uses a reference encoder. The synthetic
volume has a 40x21x28 size, so x and y have partial blocks and partial chunks
and the z edge chunk is 12 deep. Keys are absolute and offset by
(187,236,926). Blocks are forced to every encoded width, 0/1/2/4/8/16/32
(32-bit is legal but over-wide for a 512-voxel block, so it is forced). The
test round-trips through the plane decoder and the independent point decoder,
and checks that an unclipped geometry is rejected. During authoring, the
decoder was also run on 18 real chunks: z-layers 926-990, 1310-1374 and the
48-deep 1694-1742. For sections z = 0, 6, 384, 400, 768, 808 and 815, 3,000
random voxels per section matched the point decoder. Real chunks use widths
0/1/2/4 only.

## Section selection and tissue rule

Adjacent 640 nm sections cut the same nuclei almost identically, so the recipe
takes every 8th section: local z = 0, 8, ..., 808, which is 102 sections
5.12 um apart. Nuclei are about 10 um across, so neighbouring samples still
share nuclei but at clearly different cross-sections. A selected section is
kept only if at least 0.5% of its voxels are nonzero (`MIN_NONZERO_SHARE`).
Excluded indices and per-section statistics (zero share, distinct IDs, min/max
ID, SHA-256) go to `filtered/<id>/build_stats.json`. In the authoring probes,
sections at both z extremes held 2.0-3.5% nonzero voxels, so no exclusions are
expected.

## Realized output (build 2026-12-22)

- All 102 selected sections were kept; none was excluded (`excluded_z = []`).
  Nonzero share per section is 1.99-3.95%. Over all kept voxels, 96.65% are
  background.
- Each section holds 1,115-2,489 distinct nonzero IDs. The smallest nonzero ID
  in a section is between 996 and 106,143, and the largest is between 679,690
  and 810,434.
- The union of all sections holds 144,006 distinct IDs, and 139,792 of them
  are above 65,535. So the uint32 container is needed, not just declared.
- 102 x 6,291,456 B = 641,728,512 B. verify.sh re-decoded every section byte
  for byte and point-checked 200,000 voxels (6,613 of them nonzero).

## Nearest accepted families

- `bossdb_microns_minnie65_static_segmentation_2um_u64`: the same EM volume,
  but a different layer (`seg`). It holds dense ChunkedGraph neuron root IDs
  in uint64. This recipe does not re-slice it.
- `janelia_malecns_v10_connectome_segmentation_2um_u32`: the only other
  32-bit 3D EM segmentation. It is a dense fly neuron body-ID map: up to 95%
  of each kept plane is labelled, and IDs run up to 1.57e9, narrowed from
  uint64. This recipe is a sparse map of compact nuclear blobs: about 97% of
  voxels are background, and native uint32 IDs need about 20 bits. The two
  share a container and a modality, but their statistics differ.
- `coco_panoptic_val2017_labels_u8` (u32 variant): 2D photo panoptic IDs.

## Expected character (from authoring probes)

- About 96.5-98% of voxels are background 0. This is a genuinely sparse
  blob-label map, so the Strict v2 fill warning (one value >= 80%) is expected.
- Each section holds about 1,150-2,500 distinct nucleus IDs and about
  31-55k nonzero voxels. About 76% of nonzero voxels equal their x-neighbour.
- IDs observed run from about 1e3 to 8.06e5, which needs about 20 bits.
  `verify.sh` fails if every ID fits in uint16. The container is the native
  `data_type` uint32, and the top byte is always 0.

## Scripts

```bash
bash staging/bossdb_microns_minnie65_nucleus_segmentation_1um_u32/download.sh   # ~16.6 MB
bash staging/bossdb_microns_minnie65_nucleus_segmentation_1um_u32/build.sh
bash staging/bossdb_microns_minnie65_nucleus_segmentation_1um_u32/verify.sh
```

`verify.sh` does the following:

- re-checks all chunk MD5s
- re-decodes every selected section and compares it byte for byte
- re-applies the tissue rule
- checks the index fields, file sizes and sample-set equality
- rejects constant or single-ID sections
- cross-checks 200,000 random voxels with the struct-based point decoder
- compares the totals with the manifest

Expected output: 102 samples x 6,291,456 B = 641,728,512 B
(160,432,128 uint32 values).
