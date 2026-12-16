# LibreQuake v0.09-beta compiled-map baked lightmaps (uint8)

One sample per compiled map: the map's BSP **LIGHTING lump** (lump 8), written
unchanged as raw `uint8`. Each byte is the static light level the ericw-tools
`light` compiler baked for one lightmap luxel (one sample per 16x16 texels of
a face).

## Source

- Project: LibreQuake, a free replacement for the Quake game data,
  <https://github.com/lavenderdotpet/LibreQuake>
- Resource: release `v0.09-beta` asset `full.zip`, published 2025-11-05.
  - URL: <https://github.com/lavenderdotpet/LibreQuake/releases/download/v0.09-beta/full.zip>
  - 115,678,161 bytes
  - sha256 `623e463b35811216244f9ba15e0c45abc1765288650b5e3d36a899b35e4bcf3d`
    (the digest the GitHub releases API publishes for the asset)
- Maps in the archive (from `build_components.json` at the tag):
  - `full/id1/pak0.pak`: `dev`, `start`, `lq_e0m1-8`, `lq_e1m1-8` and 12
    `b_*` brush models
  - `full/id1/pak1.pak`: `lq_e2m1-7`, `lq_e3m1-7`, `lq_e4m1-8`, `lq_end` and
    `b_exbox2`
  - loose in `full/id1/maps/`: the 13 deathmatch maps `lqdm1-13`

  That is 54 level maps in total. About ten of the episode slots are small
  placeholder rooms: their `.map` sources are 52-57 KB, against 0.5-8 MB for
  real levels.
- Compiler: the maps were built by `lq1/maps/compile_maps.py` with ericw-tools
  (`qbsp -bspx`, `vis`, `light`). The per-map flags in
  `lq1/maps/src/-buildconfigs-/` are mostly `-extra4 -bounce -dirt`, with
  `-soft` or `-bouncestyled` on some maps. No map uses `-lmscale`.

## License

`docs/COPYING` in the repository is shipped in the archive as
`full/id1/docs/COPYING`. It is the BSD 3-Clause license, "Copyright © 2019-2023
Contributors to the LibreQuake project". `docs/README-IMPORTANT-LICENCE-INFO`
sets the scope of the two licenses:

> bsd3 is permissive and is what all the models textures and sounds are under
>
> gpl2 is more restrictive and just applies to the quakec, progs.dat and pop.lmp

Compiled maps are not QuakeC, `progs.dat` or `pop.lmp`, so they fall under the
project-wide BSD-3 license. The note does not name maps explicitly, so this
classification is by elimination. `docs/freedoom-docs/` carries Freedoom's own
BSD-3 `COPYING.adoc`, `CREDITS` and `README`. LibreQuake reuses only
documentation from Freedoom, and no Freedoom map data is involved.
`download.sh` fails if `COPYING` or the license-scope sentences change.

## Processing

`scripts/lq_lightmap.py` uses only the Python standard library.

1. `zipfile` reads both PACK members (CRC-checked) and the loose maps.
2. The PACK parser checks the `PACK` magic, the directory offset and length
   (length is a multiple of 64), and every entry's offset and length against
   the buffer size.
3. The BSP parser accepts the int32 version 29, `BSP2` or `2PSB` header and 15
   `(offset, length)` lumps, with every range validated. It also parses faces,
   texinfo, vertexes, edges and surfedges, plus the BSPX directory that follows
   the last lump.
4. Exclusions, each recorded per map in `filtered/<id>/ingest_stats.json`:
   - `b_*` brush models (item boxes)
   - LIGHTING lumps under 1,000 bytes
   - maps with BSPX lumps that change the luxel scale or layout (`LMSHIFT`
     other than 4, `DECOUPLED_LM`, `LMOFFSET`, `LMSTYLE`, `LMSTYLE16`)
   - maps with any face `lightofs` outside the lump
   - exact duplicates of the LIGHTING lump
   - maps whose geometry lumps (planes, vertexes, edges, surfedges) match an
     already kept map. These are placeholder rooms relit under another name.

   Candidates are processed in `(map_name, container)` order, so the first
   name wins a duplicate.
5. Each kept lump is written unchanged as
   `samples/<id>/bsp_lighting_luxels_u8/<map_name>.u8`.

Face-block structure, recorded per map in the index and the stats file:

- Each lit face has `lightofs`. Its luxel grid is w x h, computed the way
  QuakeSpasm's `CalcSurfaceExtents` does: each texture coordinate is computed
  in double precision and stored in a float32, then `floor/ceil` of the
  texture-space extents divided by 16, plus 1. Pure double arithmetic (the
  first build) mis-sized 0.3-3% of faces by one luxel row or column; pure
  float32 still mis-sized some. The double-then-float32 rule sizes every lit
  face of every kept map exactly.
- Faces with n lightstyles store n consecutive w x h blocks (1-4 styles occur).
- ericw-tools 4-byte aligns each face's block run and fills the gap with zeros.
- Realized: in all 48 kept maps the computed blocks plus alignment gaps tile
  the lump exactly, and every gap byte is 0 (`layout_conforms = true`). A map
  that does not tile exactly is excluded (`face_blocks_do_not_tile_lump`; none
  occurred), and `verify.sh` re-checks the tiling.
- Alignment padding totals 608,424 of 21,128,816 bytes (2.88%).
- The padding is kept: the samples are the lump as stored. The index fields
  `luxel_bytes_in_blocks`, `alignment_padding_bytes` and `layout_conforms`
  document it.

Not used:

- the `.lit` sidecars and BSPX `RGBLIGHTING`, which hold interleaved RGB
- miptex textures, which are palette indices shared across maps
- every other lump

## Probe facts (lqdm11, range-fetched)

- BSP29, LIGHTING 122,736 B, 2,085 faces (2,071 lit, all single-style)
- BSPX holds `BRUSHLIST` only
- all 256 values occur, H0 = 7.58 bits
- about 3.9% of bytes are 255 (overbright clamp) and about 3.0% are 0

## Realized scope

- 67 compiled maps found: 54 level maps and 13 `b_*` brush models.
- 48 maps kept, 21,128,816 bytes in total. Samples run from 11,116 B to
  2,215,196 B (`lq_e1m4`), median 313,352 B. All are BSP29, and the only BSPX
  lump present is `BRUSHLIST`.
- Excluded: 13 `b_*` brush models, plus 6 placeholder rooms that share
  geometry with a kept map (`lq_e2m6`, `lq_e2m7` -> `lq_e2m1`; `lq_e3m7` ->
  `lq_e3m5`; `lq_e4m6`, `lq_e4m7`, `lq_e4m8` -> `lq_e4m2`).
- Four placeholder rooms with distinct geometry are kept (`lq_e1m6`,
  `lq_e2m1`, `lq_e3m5`, `lq_e4m2`, about 11-12 KB each, 0.2% of the bytes).
- No map had a layout-changing BSPX lump, an out-of-range `lightofs`, or an
  exact LIGHTING duplicate.

## Caveats

- The values are compiler output (simulated illumination), not sensor
  measurements.
- Lump boundaries are natural records. Map sizes vary from tens of KB to a few
  MB.
- Deathmatch and single-player maps come from the same compiler pipeline and
  share the same format.
