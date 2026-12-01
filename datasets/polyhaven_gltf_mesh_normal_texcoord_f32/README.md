# Poly Haven glTF vertex normals and TEXCOORD_0 (float32)

The recipe emits per-vertex shading normals (`NORMAL`, VEC3) and the first UV set
(`TEXCOORD_0`, VEC2) of 513 CC0 Poly Haven 3D models. Values are read as
native IEEE-754 binary32 from each model's uncompressed glTF 2.0 `.bin`
buffer. All exports come from Khronos glTF Blender I/O (v1.x through v5.x).
There are four primary series, each with at most one sample per model:

| series | content | samples | values | bytes (realized) | median vertices |
|---|---|---:|---:|---:|---:|
| `vertex_normal_f32` | raw float (nx, ny, nz) per vertex, legacy exporters < v3.5, int16-lattice samples excluded | 168 | 4,825,551 | 19,302,204 | 4,313 |
| `vertex_normal_round4_f32` | 4-decimal-rounded (nx, ny, nz) per vertex, exporter v3.5.30 | 32 | 22,747,623 | 90,990,492 | 170,736 |
| `vertex_normal_renorm4_f32` | rounded to 4 decimals, then renormalized (nx, ny, nz), exporters >= v3.6 | 292 | 24,246,009 | 96,984,036 | 8,499 |
| `vertex_texcoord0_f32` | interleaved (u, v) per vertex, decimal-lattice samples excluded | 485 | 34,918,354 | 139,673,416 | 7,139 |

In total there are 977 samples, 86,737,537 values and 346,950,148 bytes. The
4-byte words are copied unchanged, and no value is remapped. Sample sizes range
from 200 to 874,494 vertices.

### Three exporter normal regimes

Khronos glTF Blender I/O has written NORMAL in three different ways over its
versions, so normals are partitioned by the pinned `generator` column of
`selection.tsv` (build and verify cross-check it against the glTF
`asset.generator`), parsed as `^Khronos glTF Blender I/O v(\d+)\.(\d+)\.(\d+)$`.
An unparseable generator, or any v3.5.x other than v3.5.30, fails the build.

- Raw float, versions below 3.5.0 (v1.6.8, v1.6.16, v1.7.33, v1.8.19, v3.2.40,
  v3.2.43, v3.3.32, v3.4.50): these go to `vertex_normal_f32`. They hold Blender's
  float normals without decimal rounding, and at most 35.1% of their vertices
  match the round-then-renormalize test below.
- Round4, exactly v3.5.30: these go to `vertex_normal_round4_f32`. Every component
  is rounded to 4 decimals and not renormalized. All 22,747,623 values equal
  `float32(round(x, 4))`, so each value is the float32 nearest k/10000 and
  |n| is off 1 by up to about 8e-5. These models include the large coastal scans,
  which is why the median is high.
- Round4 then renormalize, v3.6.27 through v5.2.41 (18 generators): these go to
  `vertex_normal_renorm4_f32`. Each vertex is `float32(c/|c|)` for a 4-decimal
  triple c, so the values are not on a per-component lattice. In every sample,
  91.0-100% of the vertices that are not already on the 4-decimal lattice are
  reproduced to within 2.5e-7 on all three components (`renorm4_share`).

### Two minority-lattice exclusion rules

Whole samples are dropped, never remapped. Each series is decided on its own,
so a model keeps its normal sample when its UV sample is excluded, and the
other way round. Every exclusion is recorded in `ingest_stats.json` `build_skips`
as `{asset_id, series, reason}` with all three shares. "Non-trivial" means a value
not in {0, -0, ±0.5, ±1}.

- Legacy normals on the int16 lattice (`int16_share` >= 0.02, where `int16_share`
  is the share of non-trivial components equal to `f32(round(x*32767)/32767)`).
  This excludes 20 `vertex_normal_f32` samples, with shares from 0.037 to 1.0,
  while every kept legacy sample is at most 0.0049: antique_ceramic_vase_01,
  baseball_01, brass_diya_lantern, brass_vase_01, carved_wooden_elephant,
  ceramic_vase_01, ceramic_vase_02, dutch_ship_large_01, dutch_ship_large_02,
  dutch_ship_medium, fern_02, marble_bust_01, pachira_aquatica_01,
  potted_plant_01, potted_plant_02, rock_moss_set_01, shrub_sorrel_01,
  small_wooden_table_01, tea_set_01, wooden_bucket_02.
- Decimal-lattice UVs (`uv_dec6_share` >= 0.20, where `uv_dec6_share` is the share
  of non-trivial values equal to `f32(round(x, 6))`, which also catches 4-decimal
  UVs). This excludes 28 `vertex_texcoord0_f32` samples, with shares from 0.293
  to 0.848, while every kept UV sample is at most 0.136: CashRegister_01,
  CoffeeCart_01, Megaphone_01, carved_wooden_plate, classic_laptop,
  dead_quiver_branch_01, dead_quiver_branch_02, dead_quiver_trunk,
  dirty_football, moon_rock_01 to moon_rock_07, namaqualand_boulder_03,
  namaqualand_boulder_04, namaqualand_boulder_05, oil_tin, plastic_broom,
  potted_plant_01, rock_09, rock_face_01, rollershutter_window_01,
  security_light, small_plastic_torch, vintage_suitcase.

## Selection (`selection.tsv`, `skipped.tsv`)

`discover.sh` (with `scripts/discover.py`) fetched the 2026-11-30 snapshot of
`api.polyhaven.com/assets?t=models` (522 models). For each model it also
fetched `files/<id>` and the small 1k `.gltf` JSON. The 1k JSON is used only for
its accessor table. All resolutions share the same `.bin`, so no texture is
ever fetched. Models are taken in sorted-id order, all eligible ones:

- 1 skipped: `decorative_book_set_01` has no glTF export.
- 8 skipped by a cap of at most 1,000,000 NORMAL vertices: very large
  vegetation scans (pine/fir trees, jacaranda, island trees,
  tree_small_02), 1.3M to 16.9M vertices each. Without the cap these
  would add about 840 MB of output. The cap uses the glTF accessor counts,
  not the API `polycount` field.
- Allowed: material-only extensions (`KHR_materials_*`,
  `KHR_texture_transform`) on 48 selected models. They change shading and
  texture sampling, never the vertex buffers. Any geometry extension
  (Draco, `KHR_mesh_quantization`, meshopt) or primitive-level extension
  would skip the model, but none occur in the snapshot.
- Also checked: no sparse accessors, every NORMAL/TEXCOORD_0 accessor is
  5126 FLOAT and not normalized, every glTF has a single external buffer,
  and every primitive is a triangle list. Every primitive of all 513 models
  carries TEXCOORD_0. 75 primitives also have TEXCOORD_1, which is ignored.

`selection.tsv` pins each glTF and `.bin` by URL, size and MD5, as
published by the API.

## Conversion

The primitives of each model are walked in mesh order, then primitive order. An
accessor shared by two primitives is emitted once. The slice starts at
`bufferView.byteOffset + accessor.byteOffset` and honours
`bufferView.byteStride`. All snapshot buffers are tightly packed. A model's
primitives are concatenated into one sample, since the model is the natural
record. POSITION, indices, COLOR_n, JOINTS and morph targets are not emitted.
POSITION is read only to count seam repeats for `ingest_stats.json`.
Non-finite values would skip a model. A series sample with fewer than 8 distinct
32-bit words is skipped as degenerate. Both cases are recorded in `build_skips`.
The only degenerate skip is the NORMAL sample of `office_notepads` (generator v5.1.20),
a stack of boxes whose 497 normals are all axis-aligned (3 distinct words); its
TEXCOORD_0 sample is kept. The 48 lattice exclusions above are also in `build_skips`,
so there are 49 in total. `ingest_stats.json` also carries the three shares and
the assigned normal series for every model.

`filtered/<id>/ingest_stats.json` records, per model, the number of vertices that
repeat a POSITION already seen (seam/hard-edge duplicates), zero normals,
normals off unit length by more than 1e-3 or 1e-2, and UVs outside [0, 1].

## Verification

`verify.sh` does not import the build reader. It re-walks every accessor
element by element with `struct.unpack_from` and compares the bytes and SHA-256
of every sample. It also checks the md5 of every source file, the index schema,
min/max taken from the stored f32, the manifest totals, the median of at least
1,000 values, and the 1 GB cap. It also requires that exactly the samples with fewer than 8 distinct words
were skipped. It rejects normal samples with more than 5%
non-unit vectors (|n| off 1 by more than 1e-2). For the regime split and the
exclusions it recomputes everything on its own:

- It recomputes the version partition from both `selection.tsv` and the glTF
  `asset.generator`. Each normal series' sample set must equal its regime rows
  minus the excluded samples, both as checked and as indexed.
- It recomputes `renorm4_share`, `int16_share` and `uv_dec6_share` for every
  sample. The excluded (asset, series) set must equal exactly the set derived
  from the rules (the degenerate rule plus the two lattice rules).
- Every round4 value satisfies `float32(round(x, 4)) == x`.
- Every renorm4 sample has `renorm4_share` >= 0.80 (realized minimum 0.910).
- Every `vertex_normal_f32` sample has `renorm4_share` < 0.60 (realized maximum
  0.351) and `int16_share` < 0.02 (realized maximum 0.0049).
- Every kept UV sample has `uv_dec6_share` < 0.20 (realized maximum 0.136).
- In the legacy and renorm4 series, fewer than 50% of the non-trivial components
  lie on the 4-decimal lattice (realized maximum 9.2%, `cigarette_pack`).
- The manifest's primary series ids equal the indexed series ids.

## Run

```bash
bash staging/polyhaven_gltf_mesh_normal_texcoord_f32/download.sh   # ~846 MB
bash staging/polyhaven_gltf_mesh_normal_texcoord_f32/build.sh
bash staging/polyhaven_gltf_mesh_normal_texcoord_f32/verify.sh
```

License: CC0 1.0 (https://polyhaven.com/license: "Our assets are all
licensed as CC0"). download.sh re-fetches the page and checks the statement.
