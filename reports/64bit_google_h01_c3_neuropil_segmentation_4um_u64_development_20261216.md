# H01 human cortex c3 segmentation 4096 nm uint64 development

## Outcome

Accepted `google_h01_c3_neuropil_segmentation_4um_u64`: the complete published 4096 x 4096 x 4224 nm pyramid level of the H01 human temporal cortex c3 agglomerated neuropil segmentation (Shapson-Coe et al., *Science* 2024), as native uint64 z-section label planes.

This is the third uint64 connectome label map in the corpus, after `janelia_hemibrain_v12_connectome_segmentation_1um_u64` (fly) and `bossdb_microns_minnie65_static_segmentation_2um_u64` (mouse). It differs from both in organism (human), segmentation lineage (Google FFN c3 agglomeration), ID space (about 2^28 to 2^37, with a z-block component) and archive. Strict v2 rates it STRONG: the nearest family is hemibrain at fdist 0.695, and it is not a clone.

## Source and rights

- Bucket: `gs://h01-release`, read anonymously over `https://storage.googleapis.com/h01-release/data/20210601/c3/`.
- `info`: decompressed JSON is 7,715 bytes, sha256 `77d95968…db6a8`. It declares uint64 compressed_segmentation, neuroglancer_uint64_sharded_v1 sharding (identity hash, shard_bits 0, minishard_bits 0, preshift_bits 8) and scale `4096.0x4096.0x4224.0` of size [1008,697,42] with 64^3 chunks.
- `4096.0x4096.0x4224.0/0.shard`: 33,149,877 bytes, MD5 `23fb4745bd267e802f39104751e0a34b`.
- License: CC BY 4.0. The release page `data.html` lists the c3 segmentation and states "All released datasets are licensed under a Creative Commons Attribution 4.0 License."
- Personal data: none. The values are machine-generated segment IDs over a de-identified surgical tissue fragment that the authors published openly.

## Shape and conversion

- The pure-stdlib decoder is adapted from the accepted hemibrain recipe.
  - It reads the shard index, then the gzip'd minishard index (176 chunks, the full 16x11x1 grid, none absent).
  - It maps compressed Morton chunk ids onto the grid; z contributes no bits.
  - It gunzips each chunk and decodes compressed_segmentation 8^3 blocks: uint32 headers, LSB-first packed indices, uint64 LUT entries.
  - Edge chunks are truncated to 48 x 57 x 42.
- Each sample is one full z-section: a 697 x 1008 plane, x fastest, raw little-endian uint64, with source IDs unchanged.
- A z-section is kept if at least 20% of its voxels are labelled, the same rule as hemibrain. z=0 (0.996 zero), z=13 (0.883) and z=14 (0.847) are dropped.

## Accepted output

- Samples: 39 (z=1..12, 15..41)
- Values: 27,400,464 (702,576 per sample)
- Bytes: 219,203,712 (5,620,608 per sample)
- Zero fraction of kept planes: 0.6875–0.7635, mean 0.727
- Distinct nonzero IDs: 4,934,220, of which 4,582,716 are at or above 2^32
- Labelled voxels at or above 2^32: 6,580,209 of 7,486,701 (87.9%)
- ID range: 0..105,774,886,275; bit lengths 28–37
- Encoded-bits histogram: {0: 40475, 1: 83, 2: 129, 4: 416, 8: 10981, 16: 14444}
- Aggregate SHA-256: `ed601687621fd3cf8aba10c063f288b6bdb4b0ede335318712b88386e4057b18`
- Strict v2: STRONG. best_bf 4.619, top op `zl.sparse_num`, gap_pct -1.57, nearest family hemibrain (fdist 0.6952, d_bf 0.47, c_top3 0.55). No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I re-ran it myself and it passed, comparing every plane byte for byte against the independent decoder that works voxel by voxel from the spec. build.sh and the scripts contain no network or credential code.
- **Byte inspection:** I read all 39 planes with `array('Q')`.
  - Plausible ID ranges per plane that step with z.
  - 132k–166k distinct IDs per plane.
  - About 8% of IDs are shared with the previous plane, so there are no duplicates.
- **Decode correctness:**
  - Equal-neighbour rates match within 8^3 blocks (0.090), across block boundaries (0.092) and across chunk boundaries (0.093–0.107).
  - Spatial correlation decays with distance (0.090, 0.047, 0.004, 0.000 at distances 1, 2, 8, 50). Hemibrain behaves the same way (eq1 0.17).
  - In all 176 chunks, the smallest header data offset equals 2 x n_blocks for the truncated 42-deep chunk dimensions.
- **Rights:** I fetched `data.html` myself and confirmed the CC BY 4.0 statement and the c3 listing.
- **Novelty:** `novelty.py` URL and term searches found nothing outside this candidate. The type/instrument/archive query shows the same type at 64 bits (hemibrain, MICrONS), with a new instrument line and archive. Labelled new_content_same_modality.
- **Volume:** 39 is the full population of the only level under the 1 GB cap. The 2048 nm level would produce about 1.87 GB, and mixing levels would break homogeneity.
