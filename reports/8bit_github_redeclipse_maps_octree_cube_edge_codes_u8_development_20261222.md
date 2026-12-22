# Red Eclipse 2 octree cube-edge codes uint8 development

## Outcome

`github_redeclipse_maps_octree_cube_edge_codes_u8` is accepted. It holds the native geometry codes of 46 official Red Eclipse 2 maps, one sample per map. A sample is the stored `uchar edges[12]` of every deformed (`OCTSAV_NORMAL`) octree cube in the map's `.mpz` world file. The bytes are unchanged and in the depth-first order `loadchildren()` reads them.

Each byte holds one cube edge:
- low nibble: where the solid part of the edge starts (0..8, in 1/8-cube steps)
- high nibble: where it ends
- start <= end, so only 45 codes are valid
- `0x80` is a full, undeformed edge
- `edges[0..3]` run along x, `[4..7]` along y, `[8..11]` along z

This is new content in game-level geometry, but not a new modality. That modality already exists locally:
- `freedoom_v0130_map_vertexes_x_i16`
- `unvanquished_q3map2_bsp_drawvert_x_f32`
- `supertux_level_solid_tilemap_tile_ids_u16`
- at 8 bits, game model vertex codes in `librequake_v009_mdl_vertex_frame_z_codes_u8`

What is new is the quantity: sparse-octree corner-offset codes, a voxel-shape representation that none of these families uses. The source, Red Eclipse, is also new to the corpus. Strict v2 verdict is STRONG:
- nearest family `local:nsidc_g02172_nic_weekly_ice_chart_total_concentration_u8`
- fdist 0.46, d_bf 0.35, c_top3 0.48
- production gap -0.39%

## Source and rights

- Source: GitHub `redeclipse/maps` at commit `e6a7c394709abe731a38e958453bf44925caf949`. Files are fetched from raw.githubusercontent.com.
- 46 `.mpz` files, 27,495,578 bytes. Each is pinned by size and git blob SHA-1 in `scripts/resources.tsv`.
- Map versions: 50, 51, 52, 55, 56, 58, 59, 61. World sizes: 1024 to 16384.
- License evidence, also pinned and checked phrase by phrase in `download.sh`:
  - `maps/readme.txt`: "In the absence of an explicit license, content is considered to be covered by the CC-BY-SA license, either version 4.0 or (at your option) any later version".
  - `redeclipse/base` `src/doc/all-licenses.txt` at commit `c5042ab4` has `Files: *` CC-BY-SA-4.0+. Its map exceptions:
    - neodrive, cyanide, octavus, venus, bloodlust, fortitude: CC-BY-SA-3.0
    - suspended: CC-BY-3.0
    - castle, rooftop: CC0-1.0
  - Eleven per-map `.txt` files state CC BY-SA 3.0 or 4.0; none has an NC or ND term.
- Exclusions:
  - `ubik`: its port note names an outside original author and gives no license.
  - `challenges-port-01..06`: overlapping test-room fragments of one Cube 2 map.
- The README credits the title and authors of every map, as ShareAlike requires. There is no personal data.

## Shape and conversion

Natural record: one map world file. `scripts/re_octree.py` is a pure-stdlib port of `load_world` for MAPZ v50-61. It reads:
1. gzip, then the header (magic, version, headersize 44)
2. map variables, by stored type
3. texmru
4. entities, with the pre-v56 type shifts and link rules
5. vslots, with the version-dependent changed-bits layout
6. the octree: every octsav kind and flag, and surface vertex payloads skipped from `vertmask`/`numverts` alone
7. PVS (only `suspended`, numpvs 17,395)
8. blendmap: legacy quadtree or sliced

The file must end exactly after the last section. Any trailing byte, overrun, or edge byte outside low <= high <= 8 is fatal. The 12 edge bytes of each normal cube are appended unchanged, with no nibble split, remap, axis reordering or value filter. Empty and solid cubes store no edges. Textures, materials, surfaces, entities and octree topology are not emitted.

The x/y/z edge groups stay bundled in the engine's native 12-byte record:
- All 12 bytes share one unit (1/8 cube), alphabet and encoding.
- The record is coupled across axes: it is one solid shape. lzma compresses the joint stream 43.5x, against about 35.7x for the x, y and z groups compressed separately.
- Splitting the groups would push `0x80` to 80% or more in 15 of 46 maps (z group, up to 94%).

## Accepted output

- Primary samples: 46, one per map
- Deformed cubes: 2,592,348
- Primary values and bytes: 31,108,176 (uint8)
- Median sample: 572,994 values; minimum 9,084 (`gauntlet`); maximum 2,255,628 (`octavus`)
- Distinct codes: 45 of 45; distinct 12-byte cube shapes across maps: 24,991
- `0x80` share: 67.3% overall (x 64.8%, y 63.0%, z 74.0%); per map 57.6% (`deserttrouble`) to 78.9% (`purge`)
- Aggregate SHA-256 of samples in index order: `113656f17c474d95843d9a99082ca8b5b2ca8fcb20c0d84ec1d145120fa599ef`

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I ran `verify.sh` myself; it passed (about 9 s, `verify=ok`). `build.sh` reads only `.data/downloads/<id>`.
- **Parser against the engine:** I fetched `worldio.cpp` at base commit `c5042ab4` and compared `loadc` (lines 297-415) with `read_octree`.
  - The octsav switch, `f->read(c.edges,12)`, the 6 textures, the `0x40`/`0x80`/`0x20` flags and the surface payload rules all match byte for byte.
  - Exact end of file across 46 maps and 8 versions, plus 0 invalid codes in 31.1M bytes, rules out desynchronization.
- **Bytes:**
  - Per-position histograms show three statistically identical 4-byte axis groups with the same top codes.
  - Decoded records (end:start nibbles) are coherent shapes, for example `deli` cube 1 is a 2/8-high slab and `suspended` cube 0 is a terrain slope.
  - No record is all `0x80`.
  - The highest 16-cube shingle overlap between maps is 8.6% (cyanide vs neodrive, same author), so there are no near-duplicate maps.
- **Interleave:** the driver's lag screen is skipped here because the median lag-1 difference is 0. I judged it directly using the joint-versus-split compression and fill numbers above. The bundle is consistent with accepted same-unit 8-bit axis interleaves (`physionet_wearable_exam_stress_e4_acc_i8`, `movebank_lotek_collar_activity_xy_u8`).
- **Rights:** I read readme.txt, the map entries in all-licenses.txt, and all 11 per-map `.txt` files. All are permissive (CC BY-SA 3.0/4.0+, CC BY 3.0, CC0). No credentials in any script.
- **Novelty:**
  - `novelty.py --terms`: no source overlap. The `--url` mode crashes on a malformed URL in an existing recipe, so I grepped manifests instead: no manifest references redeclipse, sauerbraten or tesseract.
  - `--type`, `--instrument` and `--archive` each return 0 matches.
  - The vocabulary shows game-geometry families at 16 and 32 bits, so the label is `new_quantity`, not the claimed `new_modality`.
