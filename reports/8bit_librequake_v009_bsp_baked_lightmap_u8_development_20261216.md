# LibreQuake v0.09-beta baked lightmap uint8: development report

## Outcome

Accepted `librequake_v009_bsp_baked_lightmap_u8`: one sample per distinct lit
compiled map of the LibreQuake v0.09-beta full release. Each sample is the
map's BSP LIGHTING lump (lump 8), written unchanged as native `uint8`.

This is the corpus's first family of baked surface illumination. Each byte is
the light level that the ericw-tools `light` compiler computed for one 16-texel
luxel of a world or brush-entity face (direct light, bounce and dirt/AO terms).
Luxels are grouped into per-face rectangular blocks. The nearest local graphics
families hold different quantities: CoinRun rendered RGB frames, Hypersim
normals, PBR roughness and displacement maps, and HDR radiance. Strict v2
measured the family as OK.

## Source and rights

- Source: GitHub release `v0.09-beta` (published 2025-11-05), asset `full.zip`
- URL: `https://github.com/lavenderdotpet/LibreQuake/releases/download/v0.09-beta/full.zip`
- Bytes: 115,678,161
- SHA-256 (the digest GitHub publishes for the asset):
  `623e463b35811216244f9ba15e0c45abc1765288650b5e3d36a899b35e4bcf3d`
- License: BSD-3-Clause (`full/id1/docs/COPYING`, "Copyright © 2019-2023
  Contributors to the LibreQuake project")

`docs/README-IMPORTANT-LICENCE-INFO` sets the scope of the project's two
licenses. BSD-3 is "what all the models textures and sounds are under", and
GPL2 "just applies to the quakec, progs.dat and pop.lmp". That note does not
name compiled maps. They are covered because:

- `docs/CREDITS` makes BSD-3 the default license for contributions
  (`L: License [bsd3(same as lq) or cc0]`);
- the map contributors listed there (fw, Greenwood, ZungryWare, therektafire,
  Nolcoz) carry no override;
- the only GPLv2 entry is the QuakeC author.

`download.sh` fails if either license text changes. The `docs/freedoom-docs/`
material is documentation only.

## Shape and conversion

- Natural record: one compiled map (`.bsp`), taken from
  - `full/id1/pak0.pak`,
  - `full/id1/pak1.pak` (Quake PACK archives, parsed in pure stdlib),
  - or loose in `full/id1/maps/`.
- Primary series: `bsp_lighting_luxels_u8`. The bytes `[ofs, ofs+len)` of lump
  8 are written verbatim as `<map>.u8`. There is no scaling, reordering or
  remapping.
- Not used:
  - `.lit` sidecars and BSPX `RGBLIGHTING` (interleaved RGB)
  - miptex textures (palette indices shared across maps)
  - every other lump
- Layout validation: the parser computes each lit face's luxel grid the way
  QuakeSpasm `CalcSurfaceExtents` does (double products stored as float32,
  then floor/ceil of extents/16, plus 1). This sizes every lit face of every
  kept map exactly. In all 48 kept maps, the blocks (one per lightstyle, 1–4
  styles) plus 0–3 byte zero alignment gaps tile the lump exactly.
- Alignment zeros are kept as stored: 608,424 B (2.88%), recorded per sample
  as `alignment_padding_bytes`.

Exclusions, each recorded in `filtered/<id>/ingest_stats.json`:

- 13 `b_*` brush-model item boxes (lumps of 136–652 B)
- 6 relit placeholder copies whose geometry matches a kept map:
  - `lq_e2m6`, `lq_e2m7` → `lq_e2m1`
  - `lq_e3m7` → `lq_e3m5`
  - `lq_e4m6`, `lq_e4m7`, `lq_e4m8` → `lq_e4m2`
- No map was excluded for layout-changing BSPX lumps, out-of-range lightofs,
  non-tiling blocks, or an exact LIGHTING duplicate.

## Accepted output

- Maps found: 67 (54 level maps + 13 brush models)
- Primary samples: 48 (47 BSP29, 1 BSP2: `lq_e2m4`)
- Primary values = bytes: 21,128,816
- Smallest sample: 11,116 B (`lq_e2m1`, a placeholder room)
- Median sample: 313,352 B (upper median; true median 296,842)
- Largest sample: 2,215,196 B (`lq_e1m4`)
- Per-map entropy: 5.17–7.70 bits per byte
- Over the whole corpus: value 0 is 8.8% of bytes (2.88% of that is padding),
  value 255 is 5.0% (overbright clamp)
- Aggregate SHA-256 over the sample hashes:
  `17499308615bbbc616b64ba2a044b017c9172dee002fa14313374338c3798eb4`
- Strict v2: OK.
  - best_bf 1.914, top operation `zl.sparse_num`, gap_pct -0.17
  - nearest family `tr_ood:lotek_activity_xy_u8`: fdist 0.27, d_bf 0.13,
    c_top3 0.22, not a clone
  - no fill, sibling or interleave warnings

Known documentation inaccuracies (the data is not affected):

- `README.md` ("Realized scope") and the builder summary say all kept maps are
  BSP29. In fact `lq_e2m4` is BSP2. Its LIGHTING lump has the same semantics,
  and the index records `bsp_format` per sample correctly.
- Four distinct placeholder rooms of about 11–12 KB each are kept (0.2% of
  bytes). Two of them, `lq_e1m6` and `lq_e3m5`, share about 62% of their face
  blocks of 32 or more luxels.

## Judge checks

- `python3 tools/autocollect/gate.py staging/librequake_v009_bsp_baked_lightmap_u8`:
  PASS, no warnings.
- `bash staging/.../verify.sh`: passed (verify_ok samples=48
  total_bytes=21128816). `sha256sum` on the local `full.zip` matches the pin.
  `build.sh` reads only that local file.
- Bytes: I imported the recipe parser from `/tmp` and decoded `lqdm11` face
  blocks. They are smooth 9x15 illumination gradients (40–126). Mean |lag-1
  diff| is 3.1–14.3 on three maps.
  - The largest single-value share is 33% (value 121, flat-lit area of
    `lqdm13`).
  - Block-hash cross-check: real levels share at most 8 blocks of 32 or more
    luxels with any other map. The only notable overlap is the placeholder pair
    above.
- Homogeneity: I fetched 5 per-map build configs from the tag. All are
  `-bounce -dirt` variants (optional `-extra4`, `-soft`, `-bouncestyled`). None
  uses `-lmscale` or a scale-changing flag, so unit and scale are uniform.
- Rights: I read `COPYING`, `README-IMPORTANT-LICENCE-INFO`, `CREDITS` and
  `README.md` from the downloaded archive itself.
- Novelty:
  - `novelty.py --url/--terms`: no lightmap, LibreQuake or luxel match outside
    this candidate, locally or downstream.
  - `--type baked_lightmap --instrument quake_bsp29_light_compiler --archive
    librequake_github_releases`: 0 members.
  - Labeled `new_quantity` rather than the card's `new_modality`, because
    rendered and graphics families already exist.
