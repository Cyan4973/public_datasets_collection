# Janelia FlyEM Hemibrain v1.2 body-ID segmentation, 1024 nm level (uint64)

The FlyEM hemibrain is a FIB-SEM connectome of the adult *Drosophila* central
brain, imaged at 8 nm, segmented by Google Connectomics, and proofread at
Janelia. This recipe collects the **v1.2 proofread body-ID segmentation** at
the published **1024 nm** pyramid level (269 x 309 x 324 voxels, downsampled
by FlyEM). Each sample is one complete z-section stored as a native
**little-endian uint64** label plane.

## Source and license

- Bucket: `gs://neuroglancer-janelia-flyem-hemibrain`, read anonymously over
  `https://storage.googleapis.com/neuroglancer-janelia-flyem-hemibrain/`.
- Resources:
  - `v1.2/segmentation/info`: 3,472 bytes, MD5 `e37f656e…2880`.
  - `v1.2/segmentation/1024.0x1024.0x1024.0/0.shard`: 21,758,008 bytes, MD5
    `f48497b172c7bef9eca54a85ec46d414` (x-goog-hash `9ISXsXLHvvnspUqF7EbUFA==`).
- The bucket README still lists `v1.0/...` paths. This recipe pins **v1.2**
  explicitly and does not use v1.0, other scales, ROI, mito or tissue-mask
  layers.
- License: CC BY 4.0. The Janelia project page
  <https://www.janelia.org/project-team/flyem/hemibrain> says "Hemibrain is
  licensed under CC-BY" and links to
  `creativecommons.org/licenses/by/4.0/`. The bucket README describes the
  bucket as "The hemibrain EM data and proofread reconstruction".
- Cite: Scheffer et al., *eLife* 2020;9:e57443.

## Decode (pure standard library)

1. **Sharded container** (`neuroglancer_uint64_sharded_v1`) with
   `shard_bits=0`, `minishard_bits=0`, `preshift_bits=9` and the identity
   hash, so there is one shard and one minishard.
   - Bytes 0–15 hold the minishard index `[start, end)`, relative to byte 16.
   - The minishard index is gzip'd. It holds `3n` uint64 values: delta-coded
     chunk ids, offsets coded as deltas from the end of the previous chunk,
     and sizes.
   - 140 chunks are listed, out of the 150 in the 5 x 5 x 6 grid.
2. **Chunk id** = neuroglancer *compressed Morton code* of the chunk grid
   position. Each dimension contributes `ceil(log2(grid_d))` bits, and
   interleaving goes x, y, z per level, skipping a dimension once its bits
   run out.
3. Each chunk is gzip'd **compressed_segmentation** data (uint64, 1 channel,
   8^3 blocks). Chunks are 64^3, and edge chunks are truncated to the volume
   bounds (13 / 53 / 4 voxels in the last x / y / z chunk).
   - Each block header is two uint32 words: a 24-bit LUT offset, an 8-bit
     `encoded_bits` value (0/1/2/4/8/16/32), and a values offset. Offsets
     count uint32 words from the start of the channel.
   - Indices are packed LSB-first in little-endian uint32 words.
   - LUT entries are uint64 values stored as two uint32 words.
4. Chunks missing from the minishard index are background `0`, following
   Neuroglancer's convention. They are counted and logged. All 10 missing
   chunks sit at grid x=4, z=4..5.
5. The full volume is assembled x-fastest. Each z-plane (309 rows x 269
   columns) is written as raw LE uint64 to
   `samples/<id>/hemibrain_v12_body_id_1024nm_u64/hemibrain_v12_seg1024nm_zNNN.u64le.bin`.

**Tissue-extent rule:** a z-section is kept only if at least 20% of its
voxels are labelled (nonzero). `verify.sh` applies the same rule. The zero
share of every slice, and whether it was kept, is recorded in
`filtered/<id>/ingest_stats.json` and in the build log.

**Realized scope:** 241 of 324 z-sections are kept. They form the contiguous
run z=40..280. The 83 dropped boundary sections are z=0..39 and z=281..323;
z=0..10 are entirely empty. Each kept plane is 664,968 bytes (83,121 values),
for 160,257,288 bytes in total. Across kept planes the zero fraction ranges
from 0.376 to 0.798, with a mean of 0.518. The stored values run from 0
to 7,112,626,758. Every kept plane has at least one ID above 2^32. Across all kept planes,
1,637,097 of 9,657,383 labelled voxels (17.0%) carry IDs above 2^32, and there
are 1,363,866 distinct values.

## Validation

- `build.sh` runs `scripts/selftest.py` first. It tests both the fast build
  decoder and the independent reference decoder against ground truth on
  synthetic data:
  - every `encoded_bits` width;
  - LUT values above 2^32;
  - edge chunks truncated to 13 x 53 x 4;
  - Morton codes over the real (5,5,6) grid and over unequal grids
    ((2,5,9), (1,3,7), (3,1,2)), where dimensions stop taking bits;
  - a synthetic shard with absent chunks.
- During authoring, both decoders were checked against each other on 3 real
  chunks fetched by range: interior chunk (2,2,2), edge chunk (4,4,3)
  (13 x 53 x 64), and z-edge chunk (0,4,5) (64 x 53 x 4). They agreed
  exactly. The interior chunk had 36,524 distinct IDs, 97% labelled, max ID
  7,112,626,381.
- `verify.sh` decodes the shard again with the per-voxel reference decoder,
  which shares no code with the build decoder. It compares every kept plane
  byte for byte, and re-checks index min/max (computed on the stored uint64),
  zero fractions, SHA-256 values, duplicate and constant planes, and the
  manifest totals. It fails if no ID exceeds 2^32, because the 64-bit width
  would then be hollow.

## Character of the material and caveats

- Values are **proofread body IDs**. They form a spatially coherent,
  piecewise-constant label field: long runs of one ID along x, shared across
  neighbouring rows and planes, with a large and sparse uint64 ID alphabet.
  IDs are categorical labels, not magnitudes. Like the accepted u8/u32
  segmentation-label families, this is a segmentation label map, here at
  native 64-bit width.
- At 1 µm voxels, many neurites are thinner than a voxel. The field is
  therefore fragmented: tens of thousands of distinct IDs per 64^3 chunk.
- This is a downsampled pyramid level (downsampled by FlyEM; the downsampling method is not documented in the bucket), not the
  8 nm native volume, which is many orders of magnitude larger than the cap.
  It is the published, stable, machine-facing artifact.
- One volume, one version, one scale, one quantity. The natural record is a
  z-section, following the CT-slice precedent. Planes are not tiled.
