# freedoom_v0130_map_vertexes_x_i16

Signed 16-bit X coordinates (Doom map units) of the vertices of every level in
the three BSD-3-Clause Freedoom v0.13.0 IWADs, one sample per level:

| WAD | levels | kept |
|---|---|---|
| `freedoom1.wad` (Phase 1, Ultimate Doom format) | E1M1-E4M9 (36) | 35 |
| `freedoom2.wad` (Phase 2, Doom II format) | MAP01-MAP32 (32) | 30 |
| `freedm.wad` (FreeDM deathmatch) | MAP01-MAP32 (32) | 32 |

One series, `vertex_x_i16` (primary, `native_numeric`, natural record
`doom_level_vertexes_lump`). Expected realization, measured on the tag's
`levels/*.wad` source files that the release WADs copy: 97 samples, 175,417
values, 350,834 bytes. The median is 1,366 vertices per level (min 217, max
6,806), and 38 levels have fewer than 1,000 vertices. `build_stats.json`
records the realized numbers.

## Same release, different material

This is **not a new source**. `freedoom-0.13.0.zip` is the same zip that the
accepted `freedoom_v0130_wad_palette_index_textures_u8` recipe downloads, and
`freedoom2.wad` is the WAD that recipe reads. The difference is the lump
material:

- that recipe reads the graphics lumps (wall patches and flats, 8-bit palette
  indices);
- this recipe reads only the level geometry lumps (`VERTEXES`, 16-bit signed
  map coordinates).

No byte is shared. `freedoom1.wad` and `freedm.wad` (the second zip) are not
used by any accepted recipe. Novelty kind: a new quantity from an
already-used release.

Nearest 16-bit families in the local corpus:

- `protomaps_osm_z15_building_coords_i16`: interleaved x,y MVT tile-space
  coordinates of building footprints, on a 0..4096 tile grid, in feature
  order.
- `google_fonts_glyf_coordinates_i16`: TrueType glyph outline points in a
  2048-unit em square.

Doom vertices are also hand-authored vector geometry. They differ in:

- coordinate frame: absolute world coordinates, from -7,744 to 10,432 on the tag sources;
- grid: a median of 92% of values per level are multiples of 8;
- order: lump order is editor creation order, followed by the node builder's
  split vertices.

Strict v2 decides on the bytes.

## Source and pins

- Tag `v0.13.0` = commit `cfb8644b1a8dc7d7d2177e6a892ccaa2922bdaae`, published 2024-01-30.
- `freedoom-0.13.0.zip`:
  - 24,143,781 bytes, sha256 `3f9b264f…9688f59` (pinned by the accepted texture recipe).
  - `freedoom1.wad`: 28,795,076 bytes, CRC-32 `0x5b55e156`, sha256 `7323bcc168c5a45ff10749b339960e98314740a734c30d4b9f3337001f9e703d`.
  - `freedoom2.wad`: 28,787,748 bytes, CRC-32 `0x68a76eb5`, sha256 `a8772e088847032510d97ba2312406a6998f21cbab44d4ff10696faa9c0ecd4b`.
- `freedm-0.13.0.zip`: 11,331,651 bytes, last-modified 2024-01-30T03:12:24Z, sha256 `b420f13508ef745d7b38e83d15e55e0fc0b09d9a503c96741cddd9773d43f7c9`.
  - `freedm.wad`: 22,218,796 bytes, CRC-32 `0xe5636b13`, sha256 `d9adc4d792627e7fc47b09067b15486da724010c71dd12831e1cf8e0755b68ad`.
  - Sizes and CRCs were read from the central directories with range requests.
- GitHub publishes no digest for these pre-2025 assets. The freedm zip and
  freedoom1/freedm WAD sha256 values were recorded at the first driver
  download (2026-12-21) and are now pinned in `download.sh`, `manifest.toml`
  and `scripts/freedoom_maps.py`; download, build and verify all check them.
- `COPYING.adoc` at the tag commit is checked against git blob `57a9f63e…`.
- **Per-level cross-pin.** The Makefile at the tag (`deutex -build
  wadinfo_*.txt`) copies the prebuilt `levels/<map>.wad` lumps into the
  IWADs. The nodes are prebuilt in the repository by `make rebuild-nodes`
  with ZenNode.
  - All 100 tag files were fetched at probe time from `raw.githubusercontent.com`
    (`v0.13.0` ref) and their git blob ids checked against the tag tree.
  - `scripts/map_provenance_v0.13.0.tsv` pins, per level, the source file, its
    git blob, the vertex count and the sha256 of its `VERTEXES` lump.
  - build and verify fail unless each release-WAD `VERTEXES` lump matches its row.

## Decode

- WAD header (`IWAD`, `numlumps`, directory offset) and the 16-byte
  directory entries (`filepos`, `size`, `name[8]`) are read with `struct`,
  and every entry is bounds-checked.
- A level is a zero-size marker named `ExMy` or `MAPxx`, followed by exactly
  `THINGS, LINEDEFS, SIDEDEFS, VERTEXES, SEGS, SSECTORS, NODES, SECTORS,
  REJECT, BLOCKMAP`. The build fails on any of these:
  - a deviation from that lump sequence;
  - a `TEXTMAP`/`ENDMAP`/`ZNODES` (UDMF) or `BEHAVIOR` (Hexen) lump anywhere;
  - a duplicate marker;
  - a `VERTEXES` length that is zero or not a multiple of 4.
- The exact expected level lists (36, 32 and 32) must match.
- `VERTEXES` holds `{int16 x, int16 y}` entries. The X members are written
  unchanged as int16 little-endian, in stored order: no sorting, no deltas,
  no within-level dedup. Editor vertices come first, then the vertices
  ZenNode added when splitting linedefs into segs.
- Y is not emitted. It is the symmetric sibling axis of the same regime, and
  emitting it would create an intra-recipe sibling clone.
- Dedup across WADs is by sha256 of the `VERTEXES` lump and of the X bytes,
  keeping the first in freedoom1, freedoom2, freedm order. There are no
  duplicates at v0.13.0: all 100 lumps and X streams are distinct. Constant
  samples are dropped (there are none).
- No size threshold. Small FreeDM arenas (217-982 vertices) are kept as
  natural records. The series median (1,366) clears the 1,000-value floor
  without dropping or concatenating anything.
- `freedoom_maps.py selftest` runs before every build. It round-trips a
  synthetic WAD with an `E1M1` level and a 1,500-vertex `MAP07` level,
  including the ±32767/-32768 extremes. It also checks that 7 malformed WADs
  are rejected: UDMF, Hexen `BEHAVIOR`, short lump sequence, `VERTEXES`
  length not a multiple of 4, duplicate marker, bad magic, and truncated
  directory.
- `verify_maps.py` is an independent decoder. It uses its own directory
  walker and the `array` module and shares no code with the builder. It
  re-derives every sample byte-for-byte from the zips and checks:
  - WAD sha256 against the manifest pins;
  - provenance dispositions, dedup and non-constancy;
  - the exact sample-file set and every index field, including min/max;
  - the volume and median floors;
  - manifest `sample_count`/`total_size_bytes`.

## Rights

`COPYING.adoc` at v0.13.0 applies BSD-3-Clause to all project content
("Copyright © 2001-2024 Contributors to the Freedoom project. All rights
reserved. Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:
..."). Both release zips ship `COPYING.txt`.

The deferred SFX sibling showed that per-asset provenance matters for
Freedoom, so the levels were reviewed per file. The review used a blob-less
clone, head `cf61a5218bc958417d9a73151a2af5d4073ee62d` (2026-12-07).
`scripts/discover_provenance.py` documents the lineage walk and its blind
spot.

1. **Post-tag history.** All 80 commits in `v0.13.0..head` touching
   `levels/` give gameplay, aesthetic or compatibility reasons. Examples:
   - FreeDM replacements because maps were "way too big" or "not fun";
   - visplane and HOM fixes;
   - a new E1M5;
   - pentagram removal;
   - AASHITTY texture replacement.

   The commit bodies were grepped for copyright, licen[cs]e, non-free, id
   software, plagiar, stolen, taken from, infring, legal, permission, hexen,
   heretic and derived. The only hit is the post-tag DM30 replacement ("the
   original author granted permission"), which concerns a map that is not in
   v0.13.0.
2. **Issue tracker.** Searches: map+copyright, level+permission,
   stolen/plagiarism/"taken from".
   - #683 (2020) asked whether Double Impact (E4) could stay after it became
     official Doom-port DLC. Maintainers: the authors gave "explicit
     permission for the Freedoom project to redistribute the levels under the
     BSD 3-clause license" (also import commit `cdf855b`, "as donated by its
     authors"). Kept.
   - #528 (2018) is CWolfRu's request that his contributions be withdrawn. It
     names levels C1M9, C2M6 and C2M7 plus sprites, and was closed without
     removal on BSD-irrevocability grounds. See exclusion 1.
   - #1655 (2026) is a GBA port. The maintainer only requires credit and
     license.
3. **Contributor and import lineage.** The scan covers the flagged
   contributors (Blastfrog/Sodaholic, WildWeasel, CWolfRu) and the
   third-party imports (Jenesis, 10sectors, idgames, donated maps).
   - **Excluded: E1M5** (freedoom1). CWolfRu's C1M9 (`581673d`, 2015) was
     moved into the E1M5 slot in `0f9fbb6` (2022). The file is the same
     139,279 bytes with a renamed marker, so the blob changed. It is still
     there at the tag, edited by mc776; the replacement "Cloudspire Keep"
     came only after the tag. The author asked for withdrawal (#528).
   - **Excluded: MAP01** (freedoom2). It holds a substantive "MAP01 revision"
     by Blastfrog (`0e70359`, 2022) on top of Sodaholic tweaks (`11672b2`,
     2015). This applies the accepted texture recipe's precaution for this
     contributor, whose sound-effect authorship claims proved false. It is
     not evidence of a problem with the map.
   - **Excluded: MAP18** (freedoom2). It is Jenesis MAP03 by Jimmy (James
     Paddock, credited in CREDITS). Blastfrog imported it (`9dfbb7c`, 2015)
     on "implicit permission" from a Doomworld post. It was moved from MAP06
     to MAP18 in `ac216d1` (2017).
   - Kept after review:
     - E1M9: Mortrixs19's new map (`df7509a`, 2023) replaced the content
       that came from CWolfRu.
     - E2M6/E2M7: CWolfRu's C2M6/C2M7 (135,132 and 120,275 bytes) left the
       game in `9ec0188` (2022). Those slots now hold former E2M4 content and
       a new map.
     - MAP06: Nex Credo MAP04 by Jayextee (`ac216d1`), replacing the Jenesis
       map.
     - MAP05: Blastfrog's 2015 edit only deleted a sector spelling "DOOM"
       and recoloured liquids. It added no authored geometry.
     - DM28: "Permission to use was granted by the original author"
       (`c5d991d`).
     - MAP32: Catoptromancy's own idgames upload (`51ac173`).
     - MAP14: the 2008 "map14: taken from 10sectors" import (`219e301`) is
       Jon Dowland's own entry (`levels/jond/map14.txt`: "My contribution to
       the 10sectors competition"; he was the project lead), later fixed by
       The Green Herring, Catoptromancy and others.

`scripts/map_provenance_v0.13.0.tsv` (100 rows) pins the result. A level with
no row, or whose `VERTEXES` hash differs from its row, fails the build.

**Caveat.** Lineage through edit commits is over-inclusive. The blob-identity
walk misses slot swaps that rename the marker, and those were reviewed by
hand from `git show --stat` sizes. The judgment that the other 97 levels are
clean rests on commit messages, CREDITS and the issue tracker. It is not a
per-vertex authorship audit.

## Scripts

- `download.sh`: curl only, resumable with `-C -` and stall detection.
  Validates sizes, the pinned zip sha256, member size/CRC, `IWAD` magic, the
  expected level markers with the vanilla lump sequence, no UDMF/Hexen lumps,
  and `VERTEXES` lengths. Checks the pinned zip and WAD sha256 digests and records them.
- `build.sh` → `scripts/freedoom_maps.py build`. Writes:
  - `samples/<id>/vertex_x_i16/<wad>_<MAP>.bin`;
  - `index/<id>/samples.jsonl` with the required fields plus wad, map,
    source member, lump/sample sha256, min, max and distinct values;
  - `filtered/<id>/build_stats.json`.
- `verify.sh` → `scripts/verify_maps.py`, the independent re-derivation.
- `scripts/discover_provenance.py`: documentation of the lineage scan only.
  It needs a git clone and is not used by the pipeline.

Logs are written to `$DATA_DIR/logs/freedoom_v0130_map_vertexes_x_i16/`.
