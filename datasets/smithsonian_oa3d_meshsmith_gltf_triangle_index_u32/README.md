# Smithsonian OA3D MeshSmith glTF triangle index buffers (uint32)

Triangle-list vertex indices of the Smithsonian Digitization Program Office's
150k-face web derivative of scanned NMNH Vertebrate Zoology skeletal
elements, from the CC0 Open Access bucket `s3://smithsonian-open-access/3d/`.
One sample per 3D package: the complete `UNSIGNED_INT` index accessor of its
`*-150k-4096-high.gltf` mesh, copied byte for byte as little-endian uint32.

- 143 packages emitted (144 pinned; one excluded, see below), 79 catalogue
  records, 27 genera (Pongo 33, Hylobates 29, Pan 15, Gorilla 12, Cebus 7,
  ...; 2 Varanus, 1 Babyrousa).
- Elements: mandible 66, cranium 47, and 30 postcranial bones (calcaneus,
  ulna, radius, femur, tibia, humerus, fibula, ...).
- 252,509,436 bytes, 63,127,359 values. 111 meshes have exactly 450,000
  indices (150k triangles); the rest have 308,706 to 449,997. Vertex counts
  range from 68,135 to 180,322, so max index values use 17 to 18 bits.

## Novelty

This is new content in the existing mesh-connectivity type, **not** a new
quantity. Nearest local families:

- `openneuro_ds002785_aomic_freesurfer_white_faces_i32`: FreeSurfer
  marching-cubes surface faces (int32). In the authoring-time preflight on
  12 samples the feature distance was 0.125, but compression behaviour
  differed: best depth-3 ratio 4.13 (field_lz) here vs 7.17 (delta_int) there
  (d_bf 0.55, c_top3 0.84), so Strict v2 does not call it a clone.
- `snap_roadnet_edges_i32`: fdist 0.49, d_bf 0.25.
- `smithsonian_openaccess_gltf_indices_u16`: same institution, but different
  files. It uses 3 API-discovered GLBs with native uint16 indices, and its
  build rejects uint32. Here the uint16 (5123) MeshSmith meshes are skipped,
  never widened.

In the preflight, transformer_demo production compression was 24.8% below
the brute-force oracle.

Strict v2 was re-run on the full 143-sample build output
(`tools/autocollect/strict_v2.py gate`, 2026-12-20) and returned
verdict STRONG: no redundant series and no clones. The nearest family is
again FreeSurfer white faces (fdist 0.127, d_bf 0.60, c_top3 0.88). Next
is `usgs_3dep_nc_geiger_laz_x_i32` (fdist 0.21). `snap_roadnet_edges_i32`
is not among the 10 nearest. Own best depth-3 ratio is 3.95 (`zl.field_lz`),
production geomean is 3.02, and the gap is -24.9%.

The only flag is an advisory interleave warning at lag 3 (ratio 0.30). This
is the triangle-list structure: corner k of consecutive triangles references
nearby vertices. The three corners are not distinct physical components.
They share one range and meaning, and their order within a triangle only
encodes winding. Split into three streams, they would be same-regime sibling
clones. The stream is kept as the native SCALAR accessor, as in the accepted
FreeSurfer faces recipe.

## Pipeline

1. `discover.sh` was run once at authoring time and is not part of the
   acquisition. It does an anonymous ListObjectsV2 of `3d/` (about 104k
   keys), then GETs every `*-high.gltf` and `scene.svx.json`.
   `scripts/discover.py` applies JSON-level rules: MeshSmith generator, no
   extensions/Draco, one triangle primitive, componentType 5125, target
   34963, no sparse, count == byteLength/4, POSITION count > 65535. That
   gives 1,311 eligible packages, all `edanmdm:nmnhvz_*`.
   - It keeps records whose `sha1(record id)` starts with hex digit 0 or 1.
     This is an unbiased 1/8 subset that bounds the per-package license
     check to 28 EDAN bucket files.
   - It dedupes by `.bin` ETag and by (record, element title); no repeats
     occurred.
   - The result is written to `selection.tsv`, which pins uuid, ETags, sizes
     and the index view offset and length.
2. `download.sh` does the following:
   - Checks the license phrases in the registry entry.
   - Per package (`scripts/fetch_package.sh`), it fetches the `.gltf` and
     `scene.svx.json` and checks their MD5 against the pinned ETag. It then
     makes one range GET of the index view, which must return 206 with the
     pinned `.bin` ETag and total size.
   - It fetches the 28 EDAN bucket files (about 231 MB) holding the
     packages' catalogue records.
   - `scripts/check_download.py` re-derives each view from the glTF and
     checks index range and triangle count. It also verifies per-package
     CC0: the record's `metadata_usage.access == "CC0"` and its
     `online_media` entry `3d_package:<uuid>` with `usage.access == "CC0"`.
3. `build.sh` (`scripts/build.py`) emits
   `samples/<id>/triangle_index_u32/<uuid>.u32le.bin` and `samples.jsonl`,
   plus `filtered/<id>/provenance.tsv` and `build_stats.json`.
4. `verify.sh` (`scripts/verify.py`) uses its own glTF parser.
   - It re-derives every view and compares bytes with the samples.
   - Per sample, it checks the index typing and that values are below the
     vertex count. It also requires at least 1,000 distinct values, a max
     index of 65536 or more (so the sample is honestly uint32), and at most
     1% degenerate triangles.
   - It checks that the manifest totals match.

Expected download: about 486 MB. That is 254.3 MB of index ranges, 231.2 MB
of EDAN metadata, and 0.9 MB of glTF/svx JSON.

## Rights

- **Bucket level:** the AWS Open Data registry entry says `License: CC0`.
- **Package level:** each emitted package must have a CC0 EDAN record that
  lists that exact `3d_package:<uuid>` as CC0. The download-time check
  enforces this.
- **Voyager boilerplate:** the Voyager `scene.svx.json` asset block carries a
  generic "(c) Smithsonian Institution. All rights reserved." string. That
  string is written by the authoring tool. The catalogue usage field is the
  Open Access program's rights statement for the object.

## Caveats

- **Excluded package:** in the 2026-12-20 download, package
  `a1decb97-9085-4b20-80b5-6ed645393e82` (`edanmdm:nmnhvz_7424604`,
  Semnopithecus johnii mandible) had no record in
  `metadata/edan/nmnhmammals/0c.txt`. Its per-package CC0 could not be
  verified, so build excluded it (`license_check.tsv`: `record_not_found`).

- **Pipeline ordering:** index order is an artefact of the DPO pipeline
  (decimation, UV unwrap, re-index). It is still the distributed,
  machine-facing topology.
- **Upper byte:** the upper byte is always 0. Values reach 17 to 18 bits.
- **Near-uniform sizes:** most samples are exactly 1,800,000 bytes.
- **Population:** the u32 population is NMNH VZ only. None of the 116
  INV/PALEO packages, or any other non-VZ package, has a `*-high.gltf`. They
  were produced by a different pipeline (GLB only), so the card's suggested
  INV/PALEO stratification is not possible. The hash subset spreads
  naturally across 27 genera and 11 element types.
