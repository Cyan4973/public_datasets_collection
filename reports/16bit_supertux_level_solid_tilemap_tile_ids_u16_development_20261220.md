# SuperTux level solid-tilemap tile ids uint16 development

## Outcome

Accepted `supertux_level_solid_tilemap_tile_ids_u16`. It holds the tile-id grids of the solid (collision/interactive) tilemap layers of every hand-authored level shipped with the open-source 2-D platformer SuperTux, pinned at commit `12c499b8bdc5bb6158f819d61e2db105f82a4b08`. Each level file is one sample.

This is the corpus's first game-level layout family. Categorical code grids already exist (segmentation label maps at u8/u16/u64, palette-indexed Freedoom textures at u8, the BabyAI symbolic grid at u8). This recipe adds a new source and a new generation process: tiles placed by hand in a level editor, in a 16-bit tileset id space full of motifs. Novelty is therefore labelled `new_source`, not the card's `new_modality`.

## Source and rights

- Source: `raw.githubusercontent.com/SuperTux/supertux/<commit>/data/levels/<path>`, 110 `.stl` files.
- Pinned bytes: 18,289,581. Each file is pinned by size, SHA-256 and git blob SHA-1 in `files.tsv`. The largest file is 848,399 bytes.
- Scope: every `.stl` in the commit's git tree (world1 31, world2 38, bonus1 30, revenge_in_redmond 8, misc 3). world3 and world4 hold no `.stl`. Worldmaps (`.stwm`), scripts and translations are not fetched.
- License: each level declares its own grant in its `(license ...)` field.
  - 106 levels read `"CC-BY-SA 4.0 International"`.
  - 4 levels (world1/intro, bonus1/high_gravity, bonus1/lies, bonus1/train_leaves_in_one_minute) read `"GPL 2+ / CC-by-sa 3.0"`; the CC BY-SA 3.0 option is taken.
  - Upstream `data/AUTHORS` says under *Levels*: "The license should be include in the file itself".
  - Per-level author and license strings go into every index row and into `attribution.json`.
- Share-alike applies to redistributed derivatives.

## Shape and conversion

- `scripts/supertux_level.py` (pure stdlib) tokenizes each s-expression document and builds the tree. It requires `(version 3)`.
- It takes each `(sector)`'s direct `(tilemap)` children that carry `(solid #t)`, then RLE-decodes `(tiles ...)`: a negative `-n` repeats the next value n times.
- It asserts the decoded length equals `W*H` and that every id is ≤ 65535.
- A level's solid tilemaps are concatenated in file order and written as little-endian uint16.
- Per-tilemap layout (sector, name, W, H, z-pos, path flag, offset) is stored in the index row, not as a series.
- Decor/background layers are excluded.
- `verify.sh` re-decodes every level with an independent bracket scanner. It compares bytes, hashes, layout, stats, licenses and manifest totals, and rejects constant or duplicate samples.

## Accepted output

- Samples: 110. No level was excluded.
- Primary values: 11,569,736
- Primary bytes: 23,139,472
- Values per sample: minimum 1,125 (three cutscene levels), median 76,392, maximum 811,440
- Solid tilemaps: 666. 241 of them are moving platforms on paths, holding only 158,883 cells.
- Tile ids: 0..8,014, with 2,491 distinct values. 84% of non-zero cells are above 255.
- Empty (0) cells: 78.9% overall, 27%–97% per level.
- Aggregate sample SHA-256: `8d95c0bb92c1fd5549c4f6a2c934137b1e6d82833d343ca164ca29408e98e6ea`
- Strict v2: STRONG. best_bf 23.0 (top op `zl.tokenize_numeric_sorted`), gap_pct −5.4.
  - Nearest neighbour: `aswf_openexr_alpha_half_f16` (fdist 0.44, d_bf 0.19).
  - No redundant series, no sibling clones, no interleave warnings.
  - Fill warning on 0. This is justified: the collision layer of a platformer is mostly air by design.

## Judge checks

- **Mechanics:** `gate.py` passes with no warnings. I ran `verify.sh` myself and it printed `verify_ok samples=110 values=11569736 bytes=23139472 median_values=76392.0`.
- **Build:** `build.sh` reads only `.data/downloads` and `files.tsv`. The build log shows `selftest_ok`, 110 samples and `excluded=0`.
- **Bytes:** I parsed all 110 samples with `struct` and checked counts, ranges, distinct values, zero and mode shares, and how many non-zero cells are above 255.
  - Rendering the 310×30 main solid tilemap of `world1/welcome_antarctica` as ASCII shows ground fill with random alternates (5368/5369), platform edge/middle/edge triplets (2067–2074) and slopes. The row-major RLE decode is correct.
  - Duplicate tilemaps add only 2,592 cells in total (repeated small moving roots and waves).
  - Same-length level pairs share no non-zero cells, so there are no near-duplicate levels.
- **Scope:** a blobless clone in `/tmp` listed the commit's tree. It holds exactly 110 `.stl` files, all under `data/levels`, matching `files.tsv` one-to-one.
- **Rights:** I tallied the `(license ...)` fields of all 110 downloaded files (106 CC BY-SA 4.0, 4 dual GPL/CC BY-SA 3.0), and fetched upstream `data/AUTHORS` and the README at the commit. The repository has CC BY-SA precedent (31 accepted manifests). No credentials are used.
- **Novelty:**
  - The terms, type, instrument and archive queries found no game-level tilemap family locally or downstream. `supertuxkart_*` is an unrelated project.
  - `novelty.py --url` crashes on a malformed URL in an existing recipe (a tooling bug), so I grepped `datasets/` and `staging/` by hand for the SuperTux host and path: no matches.
