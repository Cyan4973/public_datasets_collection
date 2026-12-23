# MegaGlest RTS map object/resource and surface-class layers (uint8) development

## Outcome

Accepted `megaglest_data_rts_map_object_resource_surface_codes_u8` from the official MegaGlest data repository at commit `f22554bcfa828545a8996e8f08a49c9f96848283`, after one repair cycle.

The recipe collects the two native int8 per-cell layers of every MegaGlest battlefield. These are hand-designed real-time-strategy maps made in the game's map editor and stored in the Glest/MegaGlest binary map format (`.gbm` v1, `.mgm` v2). It is the first 8-bit game-level tilemap family. The only other `game_level_tilemap` family is `supertux_level_solid_tilemap_tile_ids_u16`, which is 16-bit and comes from a different game and format. Novelty is `new_content_same_modality`.

The repair replaced a byte-identical dedup with a near-duplicate rule (≥ 0.95 equal cells, re-derived by verify). The rule drops the `swamp_of_sorrow.gbm` layers, which are about 99% identical to those of `six_swamp_of_sorrow.mgm`.

## Source and rights

- Source: `https://raw.githubusercontent.com/MegaGlest/megaglest-data/f22554bc.../maps/<map>`. That commit (2015-12-24) is the last one touching `maps/`.
- Files: 84 maps (51 `.mgm`, 33 `.gbm`), 6,586,152 bytes, plus three license texts (30,432 bytes). Each file is pinned by size and git blob SHA-1 in `scripts/resources.tsv`, and `download.sh` writes a per-file SHA-256 list.
- License: CC BY-SA 3.0 Unported. `docs/AUTHORS.data.txt`: "All files are released under the Terms of the Creative Commons Attribution-ShareAlike 3.0 Unported license". `docs/README.data-license.txt`: "All the game data ... are provided under the Creative Commons 'Attribution-ShareAlike 3.0 Unported' license."
- Attribution: 65 maps are credited by name in AUTHORS.data.txt. The other 19 are covered by the blanket grant and attributed in the README by the author field in their own header. `download.sh` fails if the grant text changes.

## Shape and conversion

- Natural record: one map file. Layout, from `MapPreview::loadFromFile`:
  - a 536-byte header
  - `maxFactions` × (int32 x, int32 y) start locations
  - w·h float32 heights
  - w·h int8 surfaces
  - w·h int8 objects
  - end of file
- Each primary series takes one whole int8 layer per map, unchanged, as uint8 (all stored values are non-negative), in the stored row-major order: row j outer, column i inner.
- `object_resource_codes_u8`: 0 = empty, 1..10 = editor object slot, 11..15 = resource + 10.
- `surface_class_codes_u8`: tileset surface slot 1..5.
- Heights and start locations are not emitted.
- Any parse error, non-finite height, or code out of range is fatal; nothing is clamped or remapped.
- Near-duplicate rule: maps are taken in `resources.tsv` order. A layer that agrees on ≥ 0.95 of its cells with an already-emitted layer of the same series and shape is skipped and recorded in `ingest_stats.json`.

## Accepted output

| series | samples | bytes | values per sample min / median / max | skipped layers |
|---|---|---|---|---|
| `object_resource_codes_u8` | 83 | 1,073,152 | 4,096 / 16,384 / 65,536 | `swamp_of_sorrow.gbm` (0.989014 vs `six_swamp_of_sorrow.mgm`) |
| `surface_class_codes_u8` | 82 | 1,069,056 | 4,096 / 16,384 / 65,536 | `conflict6xtreed.mgm` (1.000000 vs `conflict.gbm`), `swamp_of_sorrow.gbm` (0.996216) |

- Total: 165 samples, 2,142,208 primary bytes, median 16,384 values.
- Object histogram: 0: 769,937; 1: 168,387; 4: 39,163; 10: 22,710; 5: 17,732; 9: 15,627; 11: 10,110; 2: 8,500; 6: 8,115; 12: 7,204; 3: 3,552; 8: 1,144; 7: 971.
- Surface histogram: 1: 756,033; 2: 127,753; 3: 119,698; 5: 38,748; 4: 26,824.
- Aggregate SHA-256 of the samples concatenated in index order:
  - objects: `31afb95228ba5768b631a56da9835e82ce564faf5e89f50c5869f501b2669edf`
  - surfaces: `20177184f13bf8f081bf4959400146639f1a9d8663a9963bcb66303414dc6463`
- Strict v2: verdict OK, with no redundant series and no sibling clones.
  - Objects: nearest family `nrel_nsrdb_goes_v322_cloud_type_codes_i8` at fdist 0.387.
  - Surfaces: nearest family `bike_weathersit` at fdist 0.075 and d_bf 0.044, but c_top3 is 0.154 against the < 0.10 clone limit, so it is not a clone. If a library refresh flags it, the fallback is to drop the surface series.
- Fill warnings on both series reflect natural categorical sparsity. Per map, the object zero fraction runs from 30.9% to 91.0% and the dominant surface slot covers 35.4% to 96.0%.

## Judge checks

- `gate.py`: PASS with no warnings.
- `verify.sh`, run by me: OK, with the three expected skips re-derived.
- Rebuild in `/tmp/autocollect/<id>/data` with an absolute DATA_DIR: `samples.jsonl` and all 165 sample sha256 values are identical to the repository build.
- Independent `struct` decode of all 84 maps matches every sample (0 mismatches). Heights are finite and within 0..20, and every start location falls inside its grid.
- On the 18 non-square maps, horizontal and vertical neighbour agreement are similar, which confirms the row stride.
- Duplicate search beyond the recipe's rule (8 dihedral transforms and a 2x downsample): nothing above 0.91. With chance-corrected kappa, the only strong pair is coop6_big_river vs river_crossing (0.79 surface, 0.73 objects). It is a reworked derivative (9.6% of surface cells and 18.5% of object cells differ) and is correctly kept below the 0.95 line.
- Population: a path-only listing of the pinned commit's tree (6,003 paths) shows every `.gbm`/`.mgm` is in `maps/`, so all 84 are collected.
- Rights: I read AUTHORS.data.txt (lines 201–208) and README.data-license.txt in the downloaded files.
- Credentials and network: no credentials anywhere, and no network calls in build or verify.
- Novelty:
  - `novelty.py --terms megaglest glest`: no prior use (the SNOTEL hits are substring noise).
  - `novelty.py --url` crashes on an "Invalid IPv6 URL" parse error elsewhere in the corpus (a tooling bug), so I grepped manifests instead.
  - `--type game_level_tilemap` lists only the 16-bit SuperTux family.
- Non-blocking doc nits:
  - The README says "about 2.2 MB"; the true size is 2.14 MB.
  - `sample_geometry` says "64x64 to 256x256", but `one_on_one` is 128x32.
