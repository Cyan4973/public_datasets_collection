# Poly Haven glTF vertex normals and TEXCOORD_0 float32 development

## Outcome

Accepted `polyhaven_gltf_mesh_normal_texcoord_f32`, the per-vertex shading normals (`NORMAL`, VEC3) and first UV set (`TEXCOORD_0`, VEC2) of 513 CC0 Poly Haven 3D models. The values are read as native IEEE-754 binary32 from each model's uncompressed glTF 2.0 `.bin` buffer, as written by Khronos glTF Blender I/O.

This family is distinct from the accepted mesh recipes. `modelnet10_off_mesh_vertices_f32` holds CAD vertex positions and `smithsonian_openaccess_gltf_indices_u16` holds index buffers; neither carries normals or UVs. It is also distinct from the accepted Poly Haven recipes (HDRI EXR f32, material displacement u16, roughness u8), which ingest different files from the same CDN. Surface normals exist elsewhere only image-space at 16 bits (`apple_hypersim_normal_cam_f16`, `ambientcg_photogrammetry_normalgl_u16`). No per-vertex normal or UV texture-coordinate family exists at any width, locally or downstream.

The recipe passed after two repair cycles:
1. The first split out the v3.5.30 4-decimal normals.
2. The second split the v3.6+ round-then-renormalize normals from the legacy raw-float normals, and dropped two minority-lattice sample sets whole: int16 normals and decimal-lattice UVs.

## Source and rights

- Source: Poly Haven model library, API snapshot of 2026-11-30 (`api.polyhaven.com/assets?t=models`, 522 models; `files/<id>` per model).
- Objects: one 1k `.gltf` JSON (accessor table only, 4,462,750 bytes total) and one shared `.bin` buffer per model (841,781,576 bytes total). Each is pinned by URL, size and MD5 in `selection.tsv`. Texture JPGs are never fetched.
- Download: 513 pairs, 846,244,326 bytes, validated against the API size and MD5, plus a semantic glTF check.
- License: CC0 1.0. polyhaven.com/license states: "All assets (HDRIs, textures and 3D models) on this site are the original work of Poly Haven staff, or artists who willingly and directly donate/sell their work to Poly Haven. Our assets are all licensed as CC0". `download.sh` re-fetches the page and checks the statement.

## Shape and conversion

- Each natural record is one model.
- A sample concatenates that model's accessor data over all mesh primitives, in mesh order then primitive order; a shared accessor is emitted once.
- The 4-byte words are copied unchanged, honouring `byteOffset` and `byteStride`.
- POSITION, indices, textures and morph targets are not emitted.
- All accessors are componentType 5126 FLOAT, not normalized and not sparse, on a single external buffer, in triangle lists. Only material-only extensions occur.

Normals are partitioned on the pinned `generator` column, cross-checked against the glTF `asset.generator`, and parsed with `^Khronos glTF Blender I/O v(\d+)\.(\d+)\.(\d+)$`:
- v3.5.0 and below (8 generators, v1.6.8 to v3.4.50) go to `vertex_normal_f32`. These are raw Blender `calc_normals_split` floats; the exporter source at Blender 3.4.0 does no rounding.
- Exactly v3.5.30 goes to `vertex_normal_round4_f32`. Every component is rounded to 4 decimals and not renormalized.
- v3.6.0 and above (18 generators, v3.6.27 to v5.2.41) go to `vertex_normal_renorm4_f32`. The exporter source at Blender 3.6.0 does `np.round(normals, NORMALS_ROUNDING_DIGIT)` with `NORMALS_ROUNDING_DIGIT = 4`, then `normalize_vecs`.
- Any other v3.5.x fails the build.

Whole samples are excluded, never remapped:
- 20 legacy normal samples with `int16_share` >= 0.02, i.e. on the k/32767 lattice. Their shares run 0.037–1.0; kept samples reach at most 0.0049.
- 28 UV samples with `uv_dec6_share` >= 0.20, i.e. on a 6- or 4-decimal authoring lattice. Their shares run 0.293–0.848; kept samples reach at most 0.136.
- The degenerate `office_notepads` NORMAL sample (3 distinct words).

Selection skips 9 models. One has no glTF export. Eight vegetation scans exceed 1,000,000 NORMAL vertices; together they would add about 840 MB and break the 1 GB cap.

## Accepted output

| series | samples | values | bytes | min / median / max values |
|---|---:|---:|---:|---|
| `vertex_normal_f32` (legacy < v3.5) | 168 | 4,825,551 | 19,302,204 | 600 / 12,939 / 428,871 |
| `vertex_normal_round4_f32` (v3.5.30) | 32 | 22,747,623 | 90,990,492 | 2,622 / 512,208 / 2,367,096 |
| `vertex_normal_renorm4_f32` (>= v3.6) | 292 | 24,246,009 | 96,984,036 | 612 / 25,497 / 2,623,482 |
| `vertex_texcoord0_f32` | 485 | 34,918,354 | 139,673,416 | 400 / 14,278 / 1,748,988 |
| total | 977 | 86,737,537 | 346,950,148 | |

- Normals: 17,273,061 vertices; 0 off unit length by more than 1e-2.
- Build skips: 49 (20 int16, 28 UV, 1 degenerate).
- Aggregate SHA-256 of all samples concatenated in index order: `0f59b6f535313360915006719f4125a70e1075d7cc266b7bd68cc52ffbded740`.
- zlsim breadth: OK. Nearest families:
  - legacy normals: `hf_unitree_g1_dex3_teleop_joint_state_f32`, 0.118
  - round4 normals: `nci_ga_wa_radiometric_line_eu_k_f32`, 0.100
  - renorm4 normals: `gdelt_avgtone_f32`, 0.120
  - UVs: `leconte_chirp_trace_f32`, 0.082

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh** (run myself): VERIFY OK, 977 samples, 346,950,148 bytes, renorm4_min 0.9101, legacy_renorm4_max 0.3514, legacy_int16_max 0.0049, uv_dec6_max 0.1365.
- **Local only:** build and verify contain no network code and re-check the pinned MD5s.
- **Independent decode:** my own minimal accessor walker re-decoded 8 random samples (2 per series, exporters v1.6.16 to v5.1.18) byte-for-byte.
- **Regime sweep over every sample** (round-then-renormalize test, also trying the 26 neighbouring 4-decimal triples):
  - all 292 renorm4 samples score 0.9944–1.0 (most exactly 1.0);
  - all 168 legacy samples score at most 0.351 (Shelf_01, 222 tested vertices);
  - the 3–9% misses of the direct test are renormalization pushing a component across a rounding boundary, not a second process.
- **Exporter source:** fetched glTF-Blender-IO `gltf2_blender_gather_primitives_extract.py` at tags 3.4.0 and 3.6.0, plus `gltf2_io_constants.py` (`NORMALS_ROUNDING_DIGIT = 4`), to confirm the regimes are exporter code paths. The 3.6.0 exporter does not round UVs.
- **Threshold gaps:** checked from `ingest_stats.json` per-asset shares.
  - int16_share: kept at most 0.0049, excluded from 0.037.
  - renorm4_share: legacy at most 0.351, renorm4 from 0.910.
  - uv_dec6_share: kept at most 0.136, excluded from 0.293.
- **Bytes:**
  - Value ranges and |n| deviations match each regime.
  - Zero shares (up to 37%) come from axis-aligned hard-surface faces; mode_share stays at most 0.44.
  - No duplicate sha256 values.
  - Near-duplicates are minor publisher variants: dutch_ship_large_02's UV is inside large_01's (about 0.5% of UV bytes), and dead_quiver_trunk's normals are inside quiver_tree_01.
- **Rights:** saved polyhaven.com/license copy confirms CC0 for 3D models. No credentials in any script.
- **Novelty:** `novelty.py` with the URLs, the terms 'vertex normal', texcoord, TEXCOORD_0, glTF and 'uv coordinate', and `--type mesh_geometry --instrument polyhaven_blender_gltf_assets --archive polyhaven.com`. No normal or UV family exists at any width; the host is shared only with HDRI and texture recipes.
- **Caveats:**
  - Hard-surface models have repetitive normals.
  - The round4 series has only 32 samples, dominated by large coastal scans.
  - The legacy series is modest at 19.3 MB.
  - All series clear the floors with natural samples.
