# LibreQuake MDL vertex-animation codes uint8 development

## Outcome

Accepted `librequake_v009_mdl_vertex_frame_z_codes_u8`: native 8-bit packed vertex position codes from the animated alias models of the BSD-3 LibreQuake v0.09-beta tree. The recipe has three primary series, one per axis (X, Y, Z). The axes are de-interleaved from the `trivertx_t` record. One sample is one model on one axis.

This family is distinct from the accepted `librequake_v009_bsp_baked_lightmap_u8`. That recipe stores compiler-baked illumination from BSP `LIGHTING` lumps inside the release `full.zip`. This recipe stores quantized mesh vertex animation from the raw repository `lq1/progs/*.mdl` files, and it never reads `full.zip`.

Note: the dataset id says `z_codes` for historical reasons (the scout proposed Z only). The recipe emits all three axes because Strict v2 measured X, Y and Z as distinct.

## Source and rights

- Source: `https://raw.githubusercontent.com/lavenderdotpet/LibreQuake/v0.09-beta/lq1/progs/<name>.mdl`, tag `v0.09-beta` (commit `d1515ca9bc01e590f2d54dc496f55c9a4ed72369`)
- Files: 82 `.mdl`, 11,971,958 bytes, each pinned by size and git blob SHA-1 (`scripts/progs_mdl_pins.tsv`)
- License: BSD-3-Clause. `docs/COPYING` (1,697 B, sha256 `c3426ae1…`): "Copyright © 2019-2023 Contributors to the LibreQuake project". `docs/README-IMPORTANT-LICENCE-INFO` (706 B, sha256 `121e4f2b…`): "bsd3 is permissive and is what all the models textures and sounds are under / gpl2 is more restrictive and just applies to the quakec, progs.dat and pop.lmp". The `.mdl` files are models, so they are covered explicitly.

## Shape and conversion

Each natural record is one complete Quake alias model file. A pure-stdlib parser walks the id `modelgen.h` layout: the 84-byte header, skins (including skin groups), ST verts, triangles, simple frames, and frame groups expanded in stored order. The standard body must end exactly at end of file or at a `QMEX` exporter-extension block. 9 files carry that block, which vanilla engines ignore; any other trailing bytes are fatal.

For axis k, the sample is byte k of every 4-byte `trivertx_t` of every stored simple frame, frame-major with vertex index minor, written unchanged. The engine position is `scale[k]*code + translate[k]`. The per-model scale and translate are kept only as index metadata. Normal indices, skins, ST coordinates and triangles are not emitted.

Selection rule: keep a model only if its stored frames contain at least 2 distinct trivertx arrays. Excluded:

- 33 single-frame static meshes (10-382 values each)
- 20 models that store one pose up to 250 times (`h_*` heads, `b_*_key`, `g_*` pickups, `h_shams`, `invulner`, `w_spike`)
- `flame0`, which is a byte-identical copy of `flame`

Together these remove 225,253 of 1,088,173 values per axis (20.7%). Kept models are emitted complete.

## Accepted output

- Models validated: 82. Kept: 28 (boss, demon, dog, enforcer, fish, flame, flame2, hknight, knight, laser, ogre, oldone, player, s_light, shalrath, shambler, soldier, tarbaby, v_axe, v_light, v_nail, v_nail2, v_rock, v_rock2, v_shot, v_shot2, wizard, zombie)
- Series: `mdl_vertex_frame_x_code_u8`, `mdl_vertex_frame_y_code_u8`, `mdl_vertex_frame_z_code_u8`
- Samples: 28 per series, 84 total
- Values: 862,920 per series; 2,588,760 primary bytes in total
- Minimum sample: 45 values (laser, 9 verts × 5 frames)
- Median sample: 13,660 values
- Maximum sample: 114,543 values (player, 801 × 143)
- Aggregate SHA-256 of all samples (sorted by path): `78aa61c9d9daf8bb182d33ba8ba4813085edcfad6c9cbc44a837a706549afb4c`

Strict v2 measured STRONG for all three axes, with no redundant series, no intra-recipe sibling clones, no fill warnings and no interleave warnings:

| Axis | best_bf | Top op | Nearest family | fdist |
|---|---|---|---|---|
| X | 1.756 | `delta_int` | `imos_atf_acoustic_tag_pressure_adc_u8` | 0.400 |
| Y | 2.115 | `tokenize_numeric_sorted` | `spdf_isis2_topside_ionogram_amplitude_u8` | 0.361 |
| Z | 1.604 | `delta_int` | `tr_ood:fof2_0p1mhz_u8` | 0.347 |

## Judge checks

- **Gate and verify:** `gate.py` passed with no warnings. I re-ran `verify.sh` and it passed. It uses an independent re-parser and re-derives every sample byte for byte. `build.sh` reads only local files, and no script contains network access or credentials.
- **Completeness:** I fetched the tag tree with `gh api repos/lavenderdotpet/LibreQuake/git/trees/v0.09-beta?recursive=1` (not truncated). All 82 `lq1/progs/*.mdl` entries match the pin list in name, size and blob SHA, and the repository has no other `.mdl`.
- **Bytes:** I checked all 84 samples with stdlib Python.
  - Frame names in the 16-byte name field are readable at the parsed offsets.
  - The 4th trivertx byte never exceeds 161 (162-entry anorms table), which confirms the lane assignment.
  - Each frame's stored bboxmin/bboxmax matches the min/max of its vertex codes in 1,764 of 1,812 checks. The 48 misses are loose bboxes written by the exporter, not misalignment.
  - The `QMEX` magic sits exactly at the computed body end in all 9 trailer files. The trailer holds skin and bone names and extension data, none of it emitted.
  - Codes span 0..255 for each model. H0 is mostly 6-7.7 bits.
  - In every sample, the lag-numverts delta is far smaller than the lag-1 delta, which shows genuine frame-to-frame animation structure.
  - No sample is constant or duplicated.
- **Rights:** I read both pinned license texts myself.
- **Novelty:** `novelty.py` (URL, terms, vocabulary, and type/instrument/archive) found no MDL, vertex-animation or 8-bit mesh family locally or downstream. `mesh_geometry` exists at 16/32/64 bits, so the honest label is `new_content_same_modality`, not the card's `new_modality`.
- **Known limitations:**
  - The volume is modest (0.86 MB per axis), but it is the complete animated population of the release.
  - The 8 `v_*` view weapons have only 5-10 frames.
  - The dataset id names only Z, although the recipe emits all three axes.
