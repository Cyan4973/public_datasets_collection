# MICrONS minnie65 v117 static segmentation, 2048x2048x2560 nm, uint64 root IDs

This recipe collects the voxel label volume of the IARPA MICrONS Cortical mm^3
dataset (minnie65 portion: mouse visual cortex, serial-section TEM, agglomerated
by PyChunkedGraph). It uses the flattened static segmentation hosted in the
BossDB AWS open-data bucket, at its published 2048x2048x2560 nm pyramid level.
Each sample is one complete z-section of 752 x 512 native uint64 root IDs,
with x fastest and then y, in little-endian order. 0 means background.

## Source and version

- Layer: `precomputed://https://bossdb-open-data.s3.amazonaws.com/iarpa_microns/minnie/minnie65/seg`.
  The MICrONS Explorer data inventory (https://www.microns-explorer.org/cortical-mm3)
  lists this exact AWS path under "Version 117 static segmentation" and dates
  v117 to June 11, 2021. The shard's `Last-Modified` is 2021-07-01. The info
  JSON carries no version field of its own, so the v117 attribution rests on
  that page. `download.sh` re-checks the label but only warns if it is missing.
- Resources: `seg/info` (7,448 B, SHA-256 pinned) and
  `seg/2048x2048x2560/0.shard` (142,371,785 B; S3 single-part ETag/MD5
  `04cb19e4fda3d67db5054f8ccbf0fb69`). This shard is the only one at this
  scale (shard_bits = minishard_bits = 0), and it is downloaded whole.
- Excluded: the other 10 scales, the newer `seg_m343`, `seg_m943` and
  `seg_m1300` snapshots (on GCS; m1300's 2048 nm level is 855x631x436 and
  about 1.88 GB decoded), minnie35, nuclei, synapses and vasculature.

## License

The MICrONS Explorer Terms of Use (https://www.microns-explorer.org/terms-and-conditions)
say: "We are making all the material on this website available under the
Creative Commons Attribution 4.0 International Public Licence". The page then
reproduces the full CC BY 4.0 legal code. `download.sh` fetches the page and
fails if that sentence is gone. The BossDB bucket hosts projects under several
licences, so only the MICrONS-specific terms are relied on. Cite the MICrONS
Consortium (Nature 640, 2025) and follow the Citation Policy.

## Decode

The decoder is `scripts/microns_seg.py`, pure standard library:

1. The info JSON gives the scale `2048x2048x2560`: size [752,512,204],
   64^3 chunks, compressed_segmentation blocks of [8,8,8] (read from info, not
   hard-coded), and `neuroglancer_uint64_sharded_v1` with an identity hash and
   gzip data and index encodings.
2. Shard index: 16 bytes (one minishard). The gzip minishard index holds
   3n uint64 values: delta-coded chunk ids, delta-coded offsets and sizes.
   There are 384 chunks, which fills the 12x8x4 grid.
3. Chunk id = compressed Morton code over grid (12,8,4), i.e. 4/3/2 bits.
   Edge chunks are encoded at their clipped size, 48 in x and 12 in z. This is
   confirmed on real chunks: the first lookup-table offset equals 2 x nblocks
   for the clipped block grid (96 or 384 blocks, not 512).
4. compressed_segmentation, uint64, one channel. Each block has a 2-word
   header: a 24-bit LUT offset with an 8-bit width, then the values offset.
   Indices are packed LSB-first. LUT entries are uint64 stored as two LE words.

Self-tests: `selftest` builds a synthetic shard with a matching encoder. The
shard has partial edge chunks, one absent chunk, and blocks at every encoded
width (0/1/2/4/8/16 bits). The test round-trips it through the block decoder
and through an independent scalar point decoder. During authoring, both
decoders were also cross-checked on 5 real chunks fetched by range request:
interior, corner, and the x-edge and xz-edge chunks.

## Root-ID structure (kept verbatim)

Every nonzero ID seen so far has `id >> 56 == 12`, the ChunkedGraph root layer
of minnie65 (e.g. 864691137197206849 = 12<<56 + 8,742,071,617). The low bits
hold the segment counter. Values are written unmodified: no remapping, and the
high byte is not stripped. Build and verify both treat any nonzero value with a
different top byte as fatal. In probes, interior 64^3 chunks held about
85-92k distinct IDs with 96-99.6% nonzero voxels. At 2 um the field is
high-cardinality and fragment-like (it is the published mode-downsampled
pyramid level), not long constant runs.

## Tissue-extent rule

The bounding box includes background at its edges. A z-section is kept only if
at least 5% of its voxels are nonzero (`MIN_NONZERO_SHARE` in the script).
`verify.sh` re-applies the rule to all 204 re-decoded sections. For every
section, the per-section zero share, distinct-ID count, min/max and kept flag
are written to `filtered/<id>/build_stats.json`.

## Scripts

```bash
bash staging/bossdb_microns_minnie65_static_segmentation_2um_u64/download.sh   # ~142.5 MB
bash staging/bossdb_microns_minnie65_static_segmentation_2um_u64/build.sh
bash staging/bossdb_microns_minnie65_static_segmentation_2um_u64/verify.sh
```

`verify.sh` re-decodes the whole volume and compares every sample byte for
byte. It also checks the index fields, file sizes and sample-set equality,
rejects constant or single-ID sections, cross-checks 200,000 random voxels with
the scalar point decoder, and compares totals with the manifest.

Realized output (build 2026-12-16): all 204 z-sections pass the tissue rule
(nonzero share 0.302-0.622 per section, so no boundary section is dropped).
That gives 204 samples of 3,080,192 bytes each: 78,544,896 values and
628,359,168 bytes. All 384 chunks are present. Each section holds 62,236 to
141,865 distinct nonzero IDs, and 12,497,440 distinct root IDs appear across the
volume. Every nonzero value has top byte 12. The low 56 bits run from
3,159,750,989 to 8,742,092,353, which needs 34 bits. Shard SHA-256:
`c09c0976231174259cdffdbc54dc3fc54422b8ba35e66ff6543d7834d6878d6e`. It is
pinned in `download.sh` alongside the size and MD5.

Spatial sanity check on the decoded planes (z = 0, 100, 150): among nonzero
voxels, 11-13% equal their x or y neighbour and 10-11% equal the voxel in the
next section. Occupancy forms one contiguous tissue extent: the interior
deciles are 54-78% labelled and the edge deciles of x and y are 0-52%. At this mode-downsampled 2 um level
the field is highly fragmented: 80-90% of the IDs in a section occupy a single
voxel. It is a real label field, not long constant runs.

## Novelty and open checks

`novelty.py` finds no other BossDB or MICrONS source in the local or
downstream corpus. The nearest 64-bit segmentation family is the accepted
`janelia_hemibrain_v12_connectome_segmentation_1um_u64` (fly, body IDs below
2^33, 1 um level). On 2026-12-16 `tools/autocollect/zlsim.py gate`
(Strict v2 engine) returned verdict STRONG with no redundant series:

- This series: best_bf 5.149, top operation `zl.sparse_num`, production gap
  -0.13%.
- Hemibrain library entry: best_bf 7.392, also `zl.sparse_num`.
- d_bf = |ln(7.392/5.149)| = 0.36, far above the 0.05 clone threshold, and
  hemibrain is not among the 10 nearest feature neighbours.
- The nearest family overall (`ground_irradiance_f64`) is at fdist 0.91.
