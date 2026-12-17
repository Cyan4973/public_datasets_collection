# H01 human temporal cortex c3 neuropil segmentation, 4096 nm level (uint64)

H01 is a petavoxel serial-section multi-beam SEM volume of a roughly 1 mm^3
fragment of human temporal cortex, imaged at 4 x 4 x 33 nm by the Lichtman lab
(Harvard) and reconstructed by Google Connectomics (Shapson-Coe et al.,
*Science* 2024). This recipe collects the **c3 agglomerated neuropil
segmentation** (release `20210601`) at the published **4096 x 4096 x 4224 nm**
pyramid level (1008 x 697 x 42 voxels). Each sample is one complete z-section
stored as a native **little-endian uint64** label plane (697 rows x 1008
columns, 5,620,608 bytes).

## Source and license

- Bucket: `gs://h01-release`, read anonymously over
  `https://storage.googleapis.com/h01-release/`.
- Resources:
  - `data/20210601/c3/info`: stored gzip-encoded (778 bytes, MD5
    `f0d49879…d0c0`). The decompressed JSON is 7,715 bytes, sha256
    `77d95968…db6a8`. The recipe pins the decompressed JSON, so the check holds
    whether or not curl decompresses transparently.
  - `data/20210601/c3/4096.0x4096.0x4224.0/0.shard`: 33,149,877 bytes, MD5
    `23fb4745bd267e802f39104751e0a34b` (x-goog-hash `I/tHRb0mfoAvORBHUeCjSw==`).
- License: CC BY 4.0. <https://h01-release.storage.googleapis.com/data.html>
  lists "c3 segmentation: Neuropil segmentation
  gs://h01-release/data/20210601/c3/". Under "License" it states: "All
  released datasets are licensed under a Creative Commons Attribution 4.0
  License."
- Cite: Shapson-Coe A, Januszewski M, et al., *Science* 2024;384:eadk4858.
- **Personal data:** the tissue is a small piece of human cortex removed during
  neurosurgery and published openly by the authors. The released volume
  carries no subject identifiers. The collected values are opaque,
  machine-generated segment IDs from the flood-filling-network agglomeration
  and carry no personal data.

## Scope choices

- **c3 only.** The release also has `c2`, a more aggressive agglomeration of
  the same supervoxels. Mixing c2 and c3 would bundle two ID spaces over the
  same tissue, so c2 is excluded.
- **4096 nm only.** The next finer level (2048 nm, 2016 x 1393 x 83) would give
  about 1.87 GB of uint64 output, which is over the 1 GB cap. Planes are not
  tiled or cropped (collect, don't prepare). Only one level is used, so levels
  are never mixed.

## Decode (pure standard library)

The decoder is adapted from the accepted
`janelia_hemibrain_v12_connectome_segmentation_1um_u64` recipe, which uses the
same container and chunk encoding. It is copied into `scripts/` so this recipe
is self-contained.

1. **Sharded container** (`neuroglancer_uint64_sharded_v1`) with
   `shard_bits=0`, `minishard_bits=0`, `preshift_bits=8` and the identity
   hash, so there is one shard and one minishard (preshift has no effect).
   - Bytes 0–15 hold the minishard index `[start, end)`, relative to byte 16.
   - The gzip'd minishard index holds `3n` uint64 values: delta-coded chunk
     ids, offsets coded as deltas from the end of the previous chunk, and
     sizes.
   - It lists all 176 chunks of the 16 x 11 x 1 grid. Chunks outside the
     tissue footprint are stored as tiny all-zero chunks.
2. **Chunk id** = neuroglancer *compressed Morton code* of the chunk grid
   position. The grid is (16,11,1), so the bits are (4,4,0): a pure x/y
   interleave, and z contributes no bits.
3. Each chunk is gzip'd **compressed_segmentation** data (uint64, 1 channel,
   8^3 blocks). Chunks are 64^3. Edge chunks are truncated to 48 voxels in x,
   57 in y, and 42 in z (the whole volume is one chunk deep).
4. Chunks missing from the minishard index would be background `0`, following
   Neuroglancer's convention. They are counted in `ingest_stats.json`. None are
   missing in this shard.
5. The volume is assembled x-fastest. Each z-plane is written as raw LE uint64
   to
   `samples/<id>/h01_c3_segment_id_4096nm_u64/h01_c3_seg4096nm_zNN.u64le.bin`.

**Labelled-extent rule:** a z-section is kept only if at least 20% of its
voxels are labelled (nonzero), the same rule as hemibrain. `verify.sh` applies
the same rule. Per-slice zero fractions, kept and dropped z indices, and
ID-magnitude histograms are written to `filtered/<id>/ingest_stats.json`.

**Realized scope (build):** 39 of 42 z-sections are kept, 219,203,712 bytes
(27,400,464 uint64 values). Three sections are dropped by the 20% rule:

- z=0 is empty.
- z=13 has a zero fraction of 0.883.
- z=14 has a zero fraction of 0.846. These two sections are likely damaged or
  missing in the source.

Kept planes have a whole-plane zero fraction of 0.6875–0.7635 (mean 0.727).
Most of that is the bounding box outside the tissue footprint. The volume
holds 4,934,220 distinct nonzero IDs, of which 4,582,716 are at or above 2^32.
87.9% of kept labelled voxels carry IDs at or above 2^32. Voxel ID
bit-lengths range from 28 to 37. The most common is 36, at 35% of labelled
voxels. The
maximum ID is 105,774,886,275. The per-section maximum ID rises in steps of
about 8.8e9 every few sections, which suggests the IDs carry a z-block
component.

**Author-phase range probes (kept for reference):**

- The tissue occupies about 40% of the 1008 x 697 bounding box. 81 of the 176
  chunks are 46–48 byte all-zero chunks, and about 70 are large (over 100 KB).
- Inside tissue, about 50–80% of voxels are labelled. Expect a whole-plane zero
  fraction of roughly 0.6–0.75.
- z=0 is empty in every probed chunk, so 41 of 42 sections are expected. A
  local dip near z=13–14 (labelled share 0.04–0.44 in probed chunks) suggests
  a damaged or missing section. The build log will show whether any of these
  sections fall below 20%.
- One interior chunk held 85,273 distinct IDs, ranging from 1,275,267,033 to
  101,560,088,860, with 67% of labelled voxels above 2^32. A lower-edge chunk
  had 100% of labelled voxels above 2^32.

## Validation

- `build.sh` runs `scripts/selftest.py` first. It checks both the fast decoder
  and the independent reference decoder against ground truth on synthetic
  data:
  - all `encoded_bits` widths;
  - LUT values up to 2^37;
  - the real chunk shapes 64x64x42, 48x57x42, 48x64x42 and 64x57x42;
  - Morton codes over the real (16,11,1) grid and over unequal grids;
  - a synthetic shard with absent chunks and `preshift_bits=8`.
- During authoring, both decoders were checked against each other on 4 real
  chunks fetched by byte range: interior (9,4,0), lower-edge (2,8,0), x-edge
  (15,7,0) and corner (15,10,0). They agreed exactly.
- `verify.sh` re-decodes the shard with the per-voxel reference decoder, which
  shares no code with the build decoder. It then:
  - compares every kept plane byte for byte;
  - re-checks index min/max (computed on the stored uint64), zero fractions,
    SHA-256 values, and duplicate or constant planes;
  - checks the manifest totals;
  - fails if fewer than 25% of kept labelled voxels carry IDs at or above
    2^32 (width honesty).

## Character of the material and caveats

- The values are **agglomerated segment IDs**: a piecewise-constant label
  field with a large, sparse uint64 alphabet. IDs are categorical, not
  magnitudes.
- At 4 µm in-plane, most neurites are far thinner than a voxel. The field is
  therefore highly fragmented, with tens of thousands of distinct IDs per
  64^3 chunk.
- This is the third uint64 connectome segmentation in the corpus, after
  hemibrain (fly, FlyEM body IDs) and MICrONS (mouse, ChunkedGraph root IDs).
  It differs in organism, segmentation lineage (Google FFN c3 agglomeration),
  and ID magnitude (about 2^30–2^37, with no ChunkedGraph layer-byte
  structure). Whether it is distinct *on the bytes* is decided by the Strict
  v2 gate, not by these labels.
- Only 39 natural samples (of 42 sections) exist at this level. That is the full population
  of the only level that fits under the cap.
- The planes come from a downsampled pyramid level published by the
  authors, not the 4 nm native volume. The downsampling method is not
  documented in the bucket.
