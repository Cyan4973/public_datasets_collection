# SuperTux Level Solid-Tilemap Tile IDs (uint16)

Tile-id grids of the **solid** (collision/interactive) tilemap layers of every
hand-authored level shipped with the open-source 2D platformer
[SuperTux](https://github.com/SuperTux/supertux), pinned at commit
`12c499b8bdc5bb6158f819d61e2db105f82a4b08`. One sample per level file.

## Material

A SuperTux level (`.stl`) is an s-expression document
`(supertux-level (version 3) (name ...) (author ...) (license ...) (sector ...) ...)`.
Each `(sector ...)` holds several `(tilemap ...)` layers with `(solid #t|#f)`,
`(width W)`, `(height H)` and a run-length-encoded `(tiles ...)` integer list.
Each integer is a tile id in the game's `data/images/tiles.strf` tileset id
space; 0 means an empty cell.

The primary series takes the solid layers only: the grid Tux collides with
(ground, platforms, walls, slopes, blocks). The non-solid decor/background
layers are a different statistical regime (around 95% empty, other id ranges)
and are left out on purpose. Worldmaps (`.stwm`) are a different map type and
are also left out.

| scope | levels |
|---|---|
| world1 | 31 |
| world2 | 38 |
| bonus1 | 30 |
| revenge_in_redmond | 8 |
| misc | 3 |
| **total** | **110** (all `.stl` files under `data/levels` at the commit; world3/world4 hold no `.stl`) |

Realized build from the driver-downloaded pinned files (aggregate sample
SHA-256 `8d95c0bb…e6ea`, identical to the earlier trial build):
11,569,736 values (23,139,472 bytes); per level 1,125 to 811,440 values
(median 76,392); 666 solid tilemaps, 241 of them on a path (moving platforms).
Tile ids run from 0 to 8,014. On average 77% of non-zero cells use ids above
255, so uint16 is the native width, not a widening.

### Sparsity is inherent

Across all levels, 0 (empty) is 78.9% of the cells, and 27% to 97% per level
(the Strict v2 gate reports a median per-sample mode share of 0.89 and raises
its fill warning on that basis).
The solid layer of a platformer level is mostly air by design. Gaps, sky and
cave interiors are where the player moves. The empty runs are part of the
material, not missing data, and are kept as-is. Non-zero cells form tile
motifs (edge/middle/edge platform triplets, ground fill with random alternates
such as `11/5368/5369`, slope pairs), which give the series structure beyond
run lengths.

## Conversion

`scripts/supertux_level.py` (pure standard library):

1. Tokenize the document (strings with escapes, `;` comments, symbols,
   integers, reals, `#t`/`#f`) and build the tree. The whole file is never
   matched with a regex.
2. Require one `(supertux-level ...)` root with `(version 3)`. Any other
   version is fatal.
3. For every `(sector ...)`, take its direct `(tilemap ...)` children. A
   `(tilemap)` anywhere else is fatal. Tilemaps with `(handle ...)`,
   `(path ...)`/`(path-ref ...)`, `(name ...)` or other extra fields are
   handled by looking fields up by name.
4. Keep the tilemaps with `(solid #t)`. RLE-decode `(tiles ...)`: a negative
   integer `-n` repeats the next value `n` times. The decoded length must equal
   `W*H` and every id must be `<= 65535`. Any violation is fatal.
5. Concatenate the level's solid tilemaps in file order (sector order, then
   tilemap order) and write them as little-endian uint16 to
   `samples/<id>/solid_tile_ids_u16/<dir>__<stem>.u16le.bin`.

Per-tilemap layout (sector, tilemap name, width, height, z-pos, path flag,
value offset into the sample) is stored in each index row under
`solid_tilemaps`, so the 2-D grids can be rebuilt. It is not a series.

Filters: a level is kept only if its license string is one of the pinned CC
BY-SA grants, and its solid layers hold at least 1,000 cells with at least one
non-zero tile. All 110 levels pass. The smallest are the `misc/credits`,
`revenge_in_redmond/intro` and `outro` cutscene levels (1,125 cells each, real
non-empty layouts).

## License and attribution

Every level declares its own license in its `(license ...)` field:

- 106 levels: `"CC-BY-SA 4.0 International"` → CC BY-SA 4.0.
- 4 levels (`world1/intro.stl`, `bonus1/high_gravity.stl`, `bonus1/lies.stl`,
  `bonus1/train_leaves_in_one_minute.stl`): `"GPL 2+ / CC-by-sa 3.0"`. This is
  a dual grant, and the **CC BY-SA 3.0 option is taken**.

GPL-only, missing or unrecognised license strings are excluded (none occur at
the pinned commit). The upstream README also states that most of the data
subdirectory is CC-by-SA, but the per-level field is the grant this recipe
relies on. Each index row records `author`, `license_string` and
`license_taken`. `filtered/<id>/attribution.json` lists every level's name,
author and license for attribution. Share-alike applies to redistributed
derivatives.

## Files

- `files.tsv`: pinned list of the 110 files (path under `data/levels/`, size,
  git blob SHA-1, SHA-256).
- `discover.sh`: audit helper. It re-reads the commit's git tree objects
  (blobless, no level content) and checks `files.tsv` against them.
- `download.sh`: fetches each file from
  `raw.githubusercontent.com/SuperTux/supertux/<commit>/data/levels/<path>`
  with curl. It checks size, SHA-256 and git blob SHA-1, and checks that the
  file is a version-3 `supertux-level` document with a `(license ...)` field.
  Files already present and valid are skipped. Total 18,289,581 bytes.
- `build.sh`: runs the parser self-test on synthetic levels, then builds
  samples, `index/<id>/samples.jsonl`, `filtered/<id>/ingest_stats.json` and
  `filtered/<id>/attribution.json`.
- `verify.sh`: re-decodes every level with a separate bracket scanner (no
  shared tokenizer or tree walker), then compares sample bytes, SHA-256,
  layout offsets, stats and license records. It also checks the manifest
  totals and floors, and rejects constant samples and duplicate payloads.

## Novelty

No game-level tilemap family exists in the corpus at any width. The nearest
families are other categorical grids: segmentation label maps (u16), the
BabyAI symbolic grid (u8) and palette-indexed textures (u8). None is a
hand-authored tile layout in a 16-bit tileset id space.

Strict v2 / zlsim gate (2026-12-20): verdict STRONG, no redundant series and
no sibling clones. Own best ratio is 23.0x (top op `zl.tokenize_numeric_sorted`).
The nearest neighbour is the OpenEXR alpha half-float family (fdist 0.44,
d_bf 0.19). The FreeSurfer aparc label maps come next (fdist 0.59, d_bf 1.21).
Both are far outside the clone thresholds (fdist < 0.15, d_bf < 0.05).
