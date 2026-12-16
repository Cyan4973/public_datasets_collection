# Janelia FlyEM Hemibrain tissue-type classification, 512 nm level (uint8)

The FlyEM hemibrain is a FIB-SEM connectome of the adult *Drosophila* central
brain. Alongside the neuron segmentation, FlyEM published a machine-learned
**tissue-type classification** of the whole volume (`mask_normalized_round6`).
It assigns each voxel one of 7 classes:

| code | class |
|---|---|
| 0 | unlabelled |
| 1 | broken white tissue |
| 2 | trachea |
| 3 | cell bodies |
| 4 | dark matter |
| 5 | large dendrites |
| 6 | neuropil |
| 7 | out of bounds |

This recipe collects that layer at the published **512 nm** pyramid level
(538 x 621 x 647 voxels). Each sample is one complete z-section, stored as a
**uint8** class-code plane (621 rows x 538 columns, x fastest).

## Source and license

- Bucket: `gs://neuroglancer-janelia-flyem-hemibrain`, read anonymously over
  `https://storage.googleapis.com/neuroglancer-janelia-flyem-hemibrain/`.
- Resources:
  - `mask_normalized_round6/info`: 6,436 bytes decoded, SHA-256 `78207cad…81d2`.
    GCS stores it gzip-encoded, so it is fetched with `curl --compressed`.
  - `mask_normalized_round6/segment_properties/info`: 274 bytes decoded,
    SHA-256 `e29e18ce…93f7`. This is the class dictionary above.
  - `mask_normalized_round6/512.0x512.0x512.0/0.shard`: 15,861,560 bytes, MD5
    `7780bf5cf032e5e03e12c0c09529f3db` (x-goog-hash `d4C/XPAy5eA+EsDAlSnz2w==`),
    last modified 2020-01-14.
- License: CC BY 4.0. The Janelia project page
  <https://www.janelia.org/project-team/flyem/hemibrain> says "Hemibrain is
  licensed under CC-BY" and links to `creativecommons.org/licenses/by/4.0/`.
  The bucket README lists this layer under "Available data" as "Tissue type
  classifications — Volumetric labels (at original 16x16x16nm resolution, as
  well as downsamplings)". This is the same license evidence as the accepted
  `janelia_hemibrain_v12_connectome_segmentation_1um_u64`.
- Cite: Scheffer et al., *eLife* 2020;9:e57443.

## Relation to the accepted hemibrain recipe

`janelia_hemibrain_v12_connectome_segmentation_1um_u64` takes the **v1.2
body-ID** segmentation from the same bucket: proofread neuron IDs, sparse
uint64 IDs up to about 7.1e9, at 1024 nm. This recipe takes a **different
layer and a different quantity**: a 7-class semantic tissue classification,
with a small categorical alphabet and natural width 8 bits. The two recipes
share only the container format and the decoder design.

## Decode (pure standard library)

1. **Sharded container** (`neuroglancer_uint64_sharded_v1`) with
   `shard_bits=0`, `minishard_bits=3`, `preshift_bits=9` and the identity
   hash. This gives one shard with 8 minishards.
   - Bytes 0–127 hold eight `[start, end)` pairs, relative to byte 128.
   - Each minishard index is gzip'd and holds `3n` uint64 values: delta-coded
     chunk ids, offsets coded as deltas from the end of the previous chunk,
     and sizes.
   - A chunk's minishard is `(chunk_id >> 9) & 7`. Both decoders check this.
   - All 990 chunks of the 9 x 10 x 11 grid are listed, so none are absent.
     This was probed by range requests.
2. **Chunk id** = neuroglancer *compressed Morton code* of the chunk grid
   position. Each dimension uses 4 bits, interleaved x, y, z.
3. Each chunk is gzip'd **compressed_segmentation** data (uint64, 1 channel,
   8^3 blocks, 64^3 chunks). Edge chunks are truncated to the volume bounds
   (26 / 45 / 7 voxels in the last x / y / z chunk).
4. **Narrowing:** every LUT value that a block references must be ≤ 7, or the
   build fails. So writing uint8 is lossless.
5. The full volume is assembled x-fastest as a uint8 array. Each kept z-plane
   is written in native z order to
   `samples/<id>/hemibrain_tissue_type_512nm_u8/hemibrain_tissue512nm_zNNN.u8.bin`.

**Tissue-fraction rule:** a z-section is kept only if at least 20% of its
voxels are tissue, meaning classes 1–6 (not 0 and not 7). This drops the
boundary sections that are almost entirely out of bounds. It also bounds
0 + 7 at 80% of every kept plane. As an extra check, the build and verify
both fail if any kept plane has a single value at 80% or more. The class
counts of every slice, and whether it was kept, are recorded in
`filtered/<id>/ingest_stats.json` and in the build log.

**Realized scope** (build of the pinned shard):

- 513 of 647 z-sections kept, one contiguous run z=55..567. Each is
  538 x 621 = 334,098 bytes, so 171,392,274 bytes in total.
- Among kept sections, the largest modal share is 0.7905 and the largest
  share of 0 + 7 together is 0.7956, both below the 80% bound.
- Class mix of the kept voxels: 0: 0.5%, 1: 3.0%, 2: 4.1%, 3: 10.4%,
  4: 4.6%, 5: 7.1%, 6: 29.6%, 7: 40.7%.
- Every plane has exactly 1,695 zero (unlabelled) voxels. They form a
  one-voxel source border: column x=0 and rows y=0 and y=620. They are kept
  as published.
- Dropped sections are the boundary ones: tissue under 20% (down to 2% at the
  top end), plus z=646, which is all 0 (unlabelled).
- Aggregate SHA-256 of the kept planes:
  `08fc4dc25ca79fbf77efd0a7efc32ed3557dbbb24fc3d235e74380467652b77e`.

## Validation

- `build.sh` runs `scripts/selftest.py` first. It tests both the fast build
  decoder and the independent reference decoder against ground truth on
  synthetic data:
  - every `encoded_bits` width (0, 1, 2, 4, 8, 16, 32; wider widths are
    forced, which the format allows);
  - labels 8 and above 2^32, which both decoders must reject;
  - edge chunks truncated to 26 x 45 x 7;
  - Morton codes over the real (9,10,11) grid and over unequal grids;
  - a synthetic 8-minishard shard (preshift 9, real grid) with absent chunks.
- During authoring, both decoders agreed exactly on 6 real 512 nm chunks
  fetched by range: interior, corner, and x/y/z edges. Up to all 8 classes
  appeared in one chunk, and observed encoded_bits were 0/1/2/4. The decoders
  also agreed on the entire 1024 nm volume of the same layer.
- `verify.sh` decodes the shard again with the reference decoder. That
  decoder shares no code with the build decoder: it looks up chunks by
  hashing to the minishard, unpacks indices from big integers, and reads LUTs
  as uint32 word pairs. It then compares every kept plane byte for byte, and
  re-checks the index fields (min/max, class counts, shape), the modal-share
  bound, SHA-256 values, duplicate and constant planes, native z order, and
  the stats and manifest totals.

## Character of the material and caveats

- Values are **categorical class codes**, not magnitudes. This is a semantic
  segmentation label map: blocky regions of neuropil, cell-body rind, trachea
  and dark matter, surrounded by a large out-of-bounds (7) region.
- This is a downsampled pyramid level (downsampled by FlyEM), not the 16 nm
  native classification, which is far above the cap. It is a published,
  machine-facing artifact.
- One volume, one classifier round, one scale, one quantity. Other pyramid
  levels, the mito layer and the ROI layer are excluded. The natural record
  is a z-section, following the CT-slice precedent. Planes are not tiled.
- Adjacent z-sections at 512 nm are strongly correlated, which is inherent to
  volumetric label maps.
