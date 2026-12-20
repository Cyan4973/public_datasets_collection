# Objaverse rigged Sketchfab glTF dominant skinning weight float32 development

## Outcome

Accepted `objaverse_sketchfab_gltf_skin_weight0_f32`. Each sample is the
per-vertex dominant linear-blend-skinning (LBS) weight of one artist-rigged
Objaverse 1.0 character or creature. The value is component 0 of the glTF
`WEIGHTS_0` VEC4 FLOAT accessor, as written by Sketchfab's glTF 2.0 converter.

This is a new quantity in the local corpus. The existing `mesh_geometry`
families hold vertex coordinates (ModelNet10, Thingi10K), index topology
(Smithsonian u16, FreeSurfer i32) and Poly Haven normals/texcoords. None holds
skinning or deformation weights, and Objaverse is a new source. The recipe was
accepted after one repair cycle. The repair removed 136 byte-identical samples:
the same rig re-uploaded with different animations, since skinning weights do
not depend on the animation.

## Source and rights

- Source: `huggingface.co/datasets/allenai/objaverse` (gated=false), pinned to
  commit `d77892b9b88fbd7967754d6f022fe8fe2bec15a9`
- Scope: metadata shards `000-000`..`000-013` (14 × 5,000 objects), each pinned
  by size and LFS sha256 in `shards.tsv` (50,637,017 bytes)
- Candidates: license `by` or `cc0`, `animationCount > 0`, not age-restricted:
  3,620 objects. Each object's glb size and LFS sha256 is pinned in
  `selection.tsv`.
- License: the pinned README (sha256 `6a789df9…`) states "The use of the
  dataset as a whole is licensed under the ODC-By v1.0 license. Individual
  objects … CC-BY 4.0 - 721K objects … CC0 1.0 - 3.5K objects. The metadata
  will provide the license for each object." All 1,157 emitted objects are
  `by` (CC BY 4.0). `attribution.tsv` (auxiliary) records the uid, name,
  author and Sketchfab URL of each one.
- Acquisition: span-only. For each object there is one resolver HEAD, a range
  GET of the GLB header (JSON plus the BIN chunk header), and one range GET
  per `WEIGHTS_0` accessor. Whole glbs are never fetched. Realized download:
  1,485,872,667 bytes (50.6 MB metadata, 695.0 MB headers, 738.6 MB spans).

## Shape and conversion

The natural record is one Objaverse object (one Sketchfab model). A sample is
component 0 of every distinct float32 VEC4 `WEIGHTS_0` accessor, in
`meshes[*].primitives[*]` order. The first 4-byte word of each vertex element
is copied unchanged as little-endian IEEE-754 float32. Components 1-3, joints,
positions and animations are not emitted.

Header exclusions: no `WEIGHTS_0`, geometry-compression or primitive
extensions, `WEIGHTS_1`, any non-float/normalized/sparse/foreign accessor, and
fewer than 1,000 or more than 500,000 vertices. Value exclusions (whole object,
never repaired): non-finite or out-of-range weights, a vertex with w0 <
max(w1..w3), |Σw−1| > 1e-5, ≥95% exact 1.0 (degenerate rigid rig), and fewer
than 8 distinct words. Objects whose component-0 bytes match an earlier
object's sha256 are skipped as duplicates.

## Accepted output

- Candidates: 3,620. Download status: 1,613 ok, 1,850 no skin weights, 156
  under 1,000 vertices, 1 over 500,000
- Build skips: 456 (232 degenerate rigid, 136 duplicate in 69 groups, 42 not
  normalized, 19 out of range, 14 not sorted, 13 under 8 distinct)
- Primary samples: 1,157 (all CC BY 4.0; generators Sketchfab-12.x 974, 13.x
  178, 14.x 5)
- Primary values: 31,239,564
- Primary bytes: 124,958,256
- Minimum / median / maximum sample: 1,006 / 9,874 / 434,055 values
- Value range: [0.25, 1.0]; exact 1.0 is 39.31% of the series (per-sample
  median 36.5%, 95th percentile 83.9%, maximum 94.9%)
- Distinct float32 words across the series: 6,156,196
- Strict v2: STRONG. Nearest is `lczero_test80_selfplay_mcts_policy_f32` (fdist
  0.4234, d_bf 0.28, c_top3 0.28); best_bf 2.51 (`zl.range_pack`), production
  gap −17.14%

## Judge checks

- `gate.py staging/objaverse_sketchfab_gltf_skin_weight0_f32`: PASS, no
  warnings.
- I ran `verify.sh` myself: VERIFY OK (1,157 samples, 31,239,564 values,
  124,958,256 bytes, exact-1.0 share 0.3931, 456 skips). verify.py imports
  neither glbskin nor build. It re-derives the status, value rules and sha256
  dedupe, and fails on duplicate index sha256. build.sh reads only local files.
- Bytes (struct, all samples): 0 values below 0.25, 0 above 1, 0 non-finite.
  Mantissa trailing-zero counts fall off geometrically, so the full float32
  mantissa is used and these are not widened codes. About 4.9% of non-1 values
  sit on a k/255 lattice, concentrated in 43 upstream-quantized rigs, a minor
  natural sub-population. I decoded 3 random samples from header JSON plus
  spans with my own parser: byte-identical, max |Σw−1| ≤ 1.1e-7, 0 sort
  violations.
- Duplicates: 0 permutation duplicates (multiset sha256). The aligned 1 KB
  chunk-shared fraction is 1.87%, mostly runs of 1.0. 12 samples share more
  than 50% of their chunks with another sample: near-identical re-uploads,
  accepted as a residual.
- Fill warning: the strict_v2 mode_share (0.8675) is the maximum over 6 spaced
  files. Exact 1.0 is the real rigid-binding value, it is 39.3% of the series,
  and ≥95% rigid rigs are excluded. Justified from the source.
- Rights: I read the pinned README myself and the hash matches. Metadata
  license vocabulary: by, by-nc, by-nc-sa, by-sa, cc0. Only by/cc0 are
  selected, and all emitted objects are `by`. No credentials in any script.
- Novelty: `novelty.py --terms` matches only this recipe and its ledger row.
  `--url` crashes on a malformed corpus URL, so I grepped manifests, the
  registry and the ledger for `allenai/objaverse` instead: none. `--type
  mesh_geometry` has 5 families, none with skinning weights. Novelty kind:
  new_quantity.
