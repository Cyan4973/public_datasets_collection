# Smithsonian OA3D MeshSmith glTF triangle index uint32 development

## Outcome

Accepted `smithsonian_oa3d_meshsmith_gltf_triangle_index_u32`. Each sample is the complete `UNSIGNED_INT` triangle index buffer of one Smithsonian DPO MeshSmith 150k-face glTF 2.0 derivative of a scanned NMNH Vertebrate Zoology skeletal element. The source is the CC0 Open Access bucket `s3://smithsonian-open-access/3d/`.

This is new content in the existing mesh-connectivity modality. At 32 bits that modality already holds `openneuro_ds002785_aomic_freesurfer_white_faces_i32`, which is FreeSurfer marching-cubes cortical surfaces. This recipe adds decimated, UV-unwrapped and re-indexed museum-scan meshes. Strict v2 measures them as compression-distinct:
- best depth-3 op is `zl.field_lz` at 3.95x, against `delta_int` at 7.17x for FreeSurfer;
- d_bf 0.60, c_top3 0.88;
- production gap −24.9%.

It is also distinct from the accepted `smithsonian_openaccess_gltf_indices_u16`. That recipe has 3 API-discovered GLBs with native uint16 indices. Here the uint16 MeshSmith meshes are skipped, never widened.

## Source and rights

- Source: Smithsonian Open Access on AWS Open Data. Access is anonymous HTTPS and not requester-pays.
- Selection: discovery is by S3 ListObjectsV2 only, with no api.si.edu key. Of 2,354 listed `3d/` packages, 1,311 pass the JSON-level rules:
  - MeshSmith generator, glTF 2.0, no extensions or Draco;
  - one mode-4 primitive;
  - componentType 5125 SCALAR indices with bufferView target 34963;
  - POSITION count > 65,535.
- All 1,311 eligible packages are `edanmdm:nmnhvz_*`. An unbiased sha1 record-hash subset (first hex digit 0 or 1) gives 144 pinned packages. The pins are the uuid plus the ETag and size of the `.gltf`, `scene.svx.json` and `.bin`, and the index view offset and length.
- License, bucket level: the AWS registry entry states `License: CC0` and "released over 2.8 million CC0 interdisciplinary 2-D and 3-D images, related metadata". download.sh re-checks these phrases.
- License, package level: the record's `descriptiveNonRepeating.metadata_usage.access` must be `CC0`, and its `online_media` entry `3d_package:<uuid>` must have `usage.access = CC0`. The EDAN record is read from 28 weekly-updated bucket files.
  - Result: 143 ok, 1 `record_not_found` (a1decb97…, Semnopithecus johnii mandible), which is excluded.
  - The Voyager scene's generic "All rights reserved" asset string is boilerplate written by the authoring tool. The catalogue field is the operative rights statement.

## Shape and conversion

- Natural record: one 3D package, i.e. the single index accessor of its `*-150k-4096-high.gltf` mesh. The low and medium tiers share the identical `.bin` and are not used.
- Fetch: one HTTP range GET of exactly the index bufferView bytes. The response must be 206 with Content-Range total equal to the pinned `.bin` size and the pinned ETag.
- Output: bytes are written unchanged as little-endian uint32 (glTF mandates LE). Positions, normals and UVs are not emitted.
- Corners: the three triangle corners stay one native SCALAR stream. They are exchangeable references to the same vertex array: per-corner mean/N_vertices is about 0.49 for all three, with identical range.

## Accepted output

- Pinned packages: 144; emitted: 143 (1 excluded for an unverifiable per-package license)
- Catalogue records: 79; genera: 27 (Pongo 33, Hylobates 29, Pan 15, Gorilla 12, …)
- Elements: mandible 66, cranium 47, calcaneus 6, femur/humerus/radius/tibia/ulna 4 each, fibula 2, hindlimb 1, tarsals 1
- Primary values: 63,127,359
- Primary bytes: 252,509,436
- Sample size: min 308,706, median 450,000, max 450,000 values (111 samples at exactly 450,000)
- Vertex counts: 68,135–180,322 (median 113,997); max index uses 17–18 bits
- Aggregate SHA-256 of samples in index order: `0227e86b409db23402d82d853d88cf50b631bb7a952a8a425a73f073bf0afd51`
- Download: about 486 MB (254 MB index spans, 231 MB EDAN metadata for the license check, 0.9 MB JSON)
- Strict v2: STRONG. Nearest is FreeSurfer white faces i32 (fdist 0.127, d_bf 0.597, c_top3 0.878). Best_bf 3.95, gap −24.94%. No redundant series, sibling clones or fill warnings.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I ran `verify.sh` myself: OK (143 samples, 252,509,436 bytes). `build.py` reads only `.data/downloads`.
- **Bytes:** I decoded six samples with `struct`.
  - Every sample starts at index 0 and references every vertex. Max equals POSITION count − 1.
  - Median |Δ1| is 114–568: real connectivity, not sequential.
  - Byte 3 is always 0 and byte 2 takes 2–3 values. That is the native glTF UNSIGNED_INT width; every mesh has more than 65,535 vertices.
- **Near-duplicates:** none. No shared 10k-value prefixes. Aligned equality is at most 0.22% within one record and 0.04% between random pairs. The 15 packages of one Pongo record are distinct skeletal elements.
- **Live source:** a range GET of package ffed4982's index view returned 206 with the pinned ETag. Its first 96 bytes are identical to the sample.
- **glTF structure:** I inspected the `.gltf` JSON for that package: MeshSmith generator, accessor 3 is 5125 SCALAR with count 365,052, the view has target 34963, and there are no extensions.
- **Rights:** I read the registry yaml and EDAN record `edanmdm:nmnhvz_7254993`. `metadata_usage.access = CC0` and `3d_package:002f2567…` is `usage.access = CC0`.
- **Novelty:** `novelty.py` found no URL matches. The only 32-bit term match in this modality is FreeSurfer faces. The `--type`, `--instrument` and `--archive` searches each return 0.
- **Interleave warning:** the lag-3 warning (ratio 0.30) is a false positive. It is triangle-corner structure, and the per-corner distributions are equivalent. This follows the accepted FreeSurfer lag-6 precedent.
