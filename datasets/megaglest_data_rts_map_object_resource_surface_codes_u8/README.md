# MegaGlest RTS game maps: native per-cell object/resource and surface-class layers (uint8)

MegaGlest is an open-source 3D real-time strategy game, a continuation of
Glest. Its battlefields are binary map files (`.gbm`, Glest Binary Map, and
`.mgm`, MegaGlest Map) made in the game's map editor. Each file stores
several per-cell layers on a w x h grid. This recipe collects the two 8-bit
layers of every map in `maps/` of the official data repository. Each layer
gives one sample per map, with the bytes unchanged:

| series | stored field | values |
|---|---|---|
| `object_resource_codes_u8` | `objects` (int8 per cell) | 0 = empty; 1..10 = object class (tileset object slot: trees, dead trees, stones, bushes, water objects, statues ...); 11..15 = resource deposit, stored as resource index + 10 (gold, stone, ...) |
| `surface_class_codes_u8` | `surfaces` (int8 per cell) | 1..5 = painted ground-surface slot (editor: grass, secondary grass, road, stone, ground; each tileset textures the five slots in its own way) |

The game's own loader, `MapPreview::loadFromFile`, decodes the codes this
way: `obj <= 10` is an object, otherwise `resource = obj - 10`. Every map
uses the same slot alphabet, so a code means the same thing in every file.
All stored values are non-negative int8, so the bytes read the same as
uint8. Nothing is remapped, split or clamped.

The other layers are left out of the primary payload: the float32 height
field (not 8-bit) and the start locations (a few int32 coordinates).

## Source

- Repository: <https://github.com/MegaGlest/megaglest-data>, pinned at commit
  `f22554bcfa828545a8996e8f08a49c9f96848283` (2015-12-24, "a new 4 player map
  by atze"). This is the last commit touching `maps/`.
- Files: `https://raw.githubusercontent.com/MegaGlest/megaglest-data/<commit>/maps/<map>`.
  There are 84 maps (51 `.mgm`, 33 `.gbm`), 6,586,152 bytes in total. All of
  them are collected. `scripts/resources.tsv` gives each file's size and git
  blob SHA-1 (the object id in the commit tree). The list comes from a
  blobless, depth-1 `git fetch` of the commit followed by `git ls-tree -l`.
  The unauthenticated GitHub API was rate-limited, so `download.sh` does not
  use it.
- License texts from the same commit: `docs/AUTHORS.data.txt`,
  `docs/README.data-license.txt`, `docs/cc-by-sa-3.0-unported.txt` (30,432
  bytes).
- Format reference (not downloaded): megaglest-source
  `source/shared_lib/sources/map/map_preview.cpp` at commit
  `4ab09c64cb24b9ba00743b2d8e5ff7fb9a2d7b8d`, `MapPreview::loadFromFile` and
  `saveToFile`.

### Format

All fields are little-endian.

```
MapFileHeader, 536 bytes:
  int32 version (1 or 2), maxFactions, width, height, heightFactor, waterLevel
  char title[128]; char author[128]
  description union[256]  (v1: char[256]; v2: short_desc[128], magic, cliffLevel, cameraHeight, padding)
maxFactions x (int32 x, int32 y)   start locations
w*h float32                        heights
w*h int8                           surfaces
w*h int8                           objects
(end of file)
```

Every layer is written with `for j in 0..h-1: for i in 0..w-1`, so a sample
is an h x w grid in row-major order. The file extension does not tell the
header version. For example, `base_it.gbm` is version 2 and
`land_of_plenty2.mgm` is version 1. The parser only reads the version field.

Grid sizes at the pinned commit, from the file sizes (the build confirms
them):

| cells | maps | grid |
|---|---|---|
| 4,096 | 18 | 64x64 or 128x32 |
| 8,192 | 16 | 128x64 or 64x128 |
| 16,384 | 48 | 128x128 |
| 32,768 | 1 | 128x256 (`tropical4v4`) |
| 65,536 | 1 | 256x256 (`land_of_plenty2`) |

Realized by the build (versions: 44 v2, 40 v1; grids: 48 x 128x128,
17 x 64x64, 15 x 128x64, and one each of 64x128, 128x32, 128x256, 256x256):
the object series has 83 samples and 1,073,152 bytes. The surface series has
82 samples and 1,069,056 bytes. Three (near-)duplicate layers are skipped (see
below). In total that is 165 samples, 2,142,208 primary bytes, and a median
sample of 16,384 values.

## License and attribution

`docs/AUTHORS.data.txt` says: "All files are released under the Terms of the
Creative Commons Attribution-ShareAlike 3.0 Unported license which is included
in this distribution in the following file: cc-by-sa-3.0-unported.txt". It
adds that "a special permission was granted by the orginial authors to
publish all stuff used with the cc-by-sa unported license".
`docs/README.data-license.txt` says: "All the game data (including images and
3D models) are provided under the Creative Commons 'Attribution-ShareAlike 3.0
Unported' license."

This is CC BY-SA 3.0 Unported: any reuse must credit the authors below and
keep derived material under the same license (or a compatible later
version). `download.sh` fails if these statements change.

Map credits from the `Maps:` section of `AUTHORS.data.txt`, verbatim:

| map | author |
|---|---|
| 2rivers | Titus Tscharntke (titi) |
| 4hills8kings | Titus Tscharntke (titi) |
| 4kingdoms8kings | Eliminator (little changes by titi) |
| 6isle | Titus Tscharntke (titi) |
| 6player | atze |
| ally_resist (credited as `ally_resists`) | Trappin tweaked by ultifd |
| ally_resist_clone (header title "C4 ally resist"; credited as `coop4_ally_resist`) | Trappin |
| another_riverside | atze |
| around_the_lake | Philipp Tscharntke |
| base_it | atze |
| beat_the_enemy | Philipp Tscharntke |
| cauldron | Wciow |
| center_castle | Titus Tscharntke (titi) |
| clinch | atze |
| conflict | ttsmj |
| conflict6xtreed | Eliminator (based on 'conflict') |
| confrontation | atze (based on 'conflict') |
| domination_isles | mapmaker (from the glest forum) |
| eight_gradient | Trappin |
| end_times | original by omega modified by Trappin |
| fight_4_your_golden_right | atze |
| five_on_three | Tiger |
| forest_divide | felipeludo2011 / mod Trappin |
| four_free | atze |
| fracture | wciow |
| grandezza | atze |
| hells_clam | Titus Tscharntke (titi) |
| highlands | Titus Tscharntke (titi) |
| hills | Titus Tscharntke (titi) |
| intermezzo | atze |
| kaleidoscope | Titus Tscharntke (titi) |
| lakesway | atze |
| land_of_plenty2 | Eliminator (little changes by titi) |
| lau_lagoon | Trappin |
| loggerheads | atze |
| megakill3vs1 | Enno Tscharntke |
| no_masters | atze |
| one_king_fairplay | Titus Tscharntke (titi) |
| one_king_rules_them_all | Uncle |
| one_on_one | original glest team |
| orlog | atze |
| over_the_bridge | atze |
| overgrown_city | mapmaker and Titus Tscharntke (titi) |
| paraiso_br | carla |
| pentagon | cavavin |
| pot_hole | original by glest team, improved by Trappin |
| ragor | Titus Tscharntke (titi) |
| redoubt | Trappin |
| renkontre | atze |
| river_raid2 | James McCulloch (silnarm) |
| showdown_3way | atze |
| simple_river_8_player | atze |
| stone_and_wood | Enno Tscharntke |
| straight_battle | Titus Tscharntke (titi) |
| swamp_of_hope | atze |
| team_island | Titus Tscharntke (titi) |
| team_island4 | Titus Tscharntke (titi) |
| teamplay | Titus Tscharntke (titi) |
| three_bridges | atze |
| tour_de_force | atze |
| tropical4v4 | Titus Tscharntke (titi) |
| tropical_arena | mapmaker (from the glest forum) |
| tt_goldrush_v2 | Titus Tscharntke (titi) |
| unforgotten | atze |
| wadi_nefud2 | Trappin |
| waterworld | Titus Tscharntke (titi) |

`AUTHORS.data.txt` does not name the other 18 maps. They fall under the
blanket grant "All files are released ...". Below, each is attributed by the
`author` field in its own header (read from a header range probe). Where that
field is empty, the map is attributed to the MegaGlest Team / Glest Team
contributors.

| map | header author field |
|---|---|
| canoe | (empty) |
| cliff_valley | titi |
| coop6_big_river | trappon |
| desanction | atze |
| forest_for_four | (empty) |
| four_rivers | Glest Team (title "Four Corners") |
| highcliff | (empty) |
| in_the_forest | (empty) |
| island_siege | (empty) |
| meteor | titi |
| mountains | (empty) |
| prevention | atze |
| randomhill | titi |
| river_crossing | (empty) |
| six_swamp_of_sorrow | glest team |
| swamp_of_sorrow | (empty) |
| twisty_canyon | Glest Team (title "Riverside") |
| valley_of_death | (empty) |

The index rows (`map_title`, `map_author_field`) and
`filtered/<id>/ingest_stats.json` record each map's header title and author
field.

## Processing

- `download.sh` fetches the 87 pinned files with resumable curl and checks
  each one's size and git blob SHA-1. Each map must have version 1 or 2,
  maxFactions 1..8, the size identity `536 + 8*maxFactions + 6*w*h`, surface
  codes 1..5 and object codes 0..15. The license fragments must be present.
  `download.sh` then writes `SHA256SUMS`.
- `build.sh` first runs `scripts/selftest_synthetic.py`. The self-test
  writes synthetic v1 and v2 maps on non-square grids and checks the exact
  layers, the row order and the independent tail extractor. It also checks
  that these inputs are rejected: trailing or truncated files, version 3,
  maxFactions 9, NaN heights, surface 0 or 6, object 16 and object -1. Then
  `scripts/megaglest_layers.py build` parses each map in order, as
  `loadFromFile` does. The file must end exactly after the object layer,
  every height must be finite (a check on layer alignment), and every code
  must be in range. Each layer goes to
  `samples/<id>/<series>/<map>.u8` (rows j outer, columns i inner). Each
  index row has the standard fields plus `sample_shape` `[h, w]`, the map
  version, faction count, title, author field, min/max, distinct values,
  zero and mode fractions, and sha256.
- `verify.sh` re-derives every sample a second way: it reads the header
  fields by explicit offset and slices the layers from the end of the file.
  It compares the result byte for byte with the samples. It also checks the
  index fields and statistics, rejects constant samples and byte-identical
  samples within a series, and checks the floors and the manifest totals.
- Near-duplicate rule (both series): maps are taken in `resources.tsv`
  order. Each layer is compared with every layer of the same series and the
  same (h, w) that has already been emitted, cell by cell, in the stored
  orientation only (no flips or rotations). If 95% or more of the cells are
  equal, the layer is not written. A byte-identical layer (fraction 1.0) is
  the special case. Build records each skip under
  `skipped_duplicate_layers` in `ingest_stats.json`, with `map_file`,
  `duplicate_of` and `equal_cell_fraction`. Verify re-derives the skip set
  on its own from the tail-sliced layers, using a plain per-cell count. It
  checks that skipped maps have no index row and no file, and that no two
  emitted samples of one series and shape agree on 95% or more of their
  cells. At the pinned commit exactly three layers are skipped:

  | series | skipped map | duplicate of | equal cells |
  |---|---|---|---|
  | surface | `conflict6xtreed.mgm` | `conflict.gbm` | 1.000000 (byte-identical) |
  | surface | `swamp_of_sorrow.gbm` | `six_swamp_of_sorrow.mgm` | 0.996216 (62 of 16,384 cells differ) |
  | objects | `swamp_of_sorrow.gbm` | `six_swamp_of_sorrow.mgm` | 0.989014 (180 of 16,384 cells differ) |

  The object layer of `conflict6xtreed.mgm` differs from `conflict.gbm`'s and
  is kept. The threshold falls in a clear gap. The highest agreement between
  two emitted samples is 0.904 for surfaces (`coop6_big_river` vs
  `river_crossing`) and 0.821 for objects (`cliff_valley` vs `waterworld`;
  `conflict` vs `conflict6xtreed` is 0.820). Both of those pairs are
  kept.

Missing values: none exist. Every cell stores both codes. Any parse or range
failure is fatal, and nothing is clamped. The only things skipped are the
three duplicate layers described above.

## Scope, shape and caveats

- Scope: every map in the repository's `maps/` directory at the pinned
  commit. All 84 maps are parsed; 83 object samples + 82 surface samples =
  165 samples. Three layers are skipped as (near-)duplicates, as above: both
  layers of `swamp_of_sorrow.gbm` and the surface layer of
  `conflict6xtreed.mgm`. Nothing else is subset.
- The object layer is sparse. Across the 83 emitted object samples, 71.7% of cells are empty
  (code 0); per map this ranges from 30.9% (`4kingdoms8kings`) to 91.0%
  (`cliff_valley`). No map has an almost-empty object layer. The other cells
  are clustered forests (code 1, 15.7%), stone, bush and other object slots,
  and resource deposits (11 = 0.9%, 12 = 0.7%). Codes 13..15 never occur.
  The surface layer is made of large hand-painted blobs. Slot 1 makes up
  70.7% overall, and the dominant slot covers 35.4% (`paraiso_br`) to 96.0%
  (`4kingdoms8kings`) of a map. The build reports per-map zero and mode
  fractions in the index and `ingest_stats.json`.
- Derived maps exist. `swamp_of_sorrow.gbm` and `six_swamp_of_sorrow.mgm` are
  essentially the same map: about 99% identical (99.6% of surface cells and
  98.9% of object cells are equal; the 6-player version only adds a few
  edits). Emitting both would put the same content in the corpus twice, so
  only the earlier one in `resources.tsv` order (`six_swamp_of_sorrow`) is
  kept. The surface layer of `conflict6xtreed` is byte-identical to
  `conflict`'s and is dropped the same way. Some other variants share an
  origin but have been substantially reworked, so they stay below the 95%
  threshold and are kept: `ally_resist` / `ally_resist_clone`, the rest of
  the `conflict` / `conflict6xtreed` / `confrontation` family, and
  `coop6_big_river` / `river_crossing` (90.4% equal surface cells, the
  closest kept pair).
- The material is small: about 2.2 MB of primary bytes, the whole natural
  population of the source. These are hand-designed game levels, not
  instrument measurements. They are numeric as stored categorical cell codes,
  like the accepted SuperTux tilemap and Red Eclipse octree code families.
- Strict v2 (`tools/autocollect/strict_v2.py gate`, re-run on the output
  after the near-duplicate rule): verdict OK, with no redundant series and no
  sibling clones. The surface layer's nearest family is still
  `bike_weathersit` (local `bike_sharing_uci` and the Transformer training
  family): fdist 0.075 (< 0.15), d_bf 0.044 (< 0.05), c_top3 0.154
  (threshold < 0.10). It is not a clone because of c_top3. The margin is
  wider than the 0.1013 of the previous build, but fdist and d_bf are both
  below their thresholds. If a later library refresh flags it, drop the
  surface series and keep the object layer. The object layer's nearest
  family is `nrel_nsrdb_goes_v322_cloud_type_codes_i8` at fdist 0.39, far
  from a clone (best_bf 7.68 vs 4.21). Both series get fill warnings: the
  mode share in the tool's sampled elements is 0.90 (objects) and 0.94
  (surfaces).
