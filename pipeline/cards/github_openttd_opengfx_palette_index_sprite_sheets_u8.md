# OpenGFX Base Graphics Set for OpenTTD (GitHub OpenTTD/OpenGFX, GPL-2.0): Native 8-bit Palette-Index Sprite Sheets (sprites/png/**/*.png, PNG colour type 3, bit depth 8, one shared 256-entry TTD DOS palette, md5 of PLTE identical across files; index 0 = transparent, 255 = white template framing, company-colour remap and animated-water index ranges kept as stored), Row-Major as Stored, One Complete Sprite-Sheet PNG per Sample (all 530 PNGs under sprites/png at a pinned commit: terrain, houses, industries, trains, infrastructure, trees, aircraft, GUI, manager faces), UInt8

- Candidate id: `github_openttd_opengfx_palette_index_sprite_sheets_u8`
- Width: uint8
- Quantity: Per-pixel palette index into the fixed Transport Tycoon DOS palette, which is organised as 8-16-shade colour ramps, so index order follows brightness within a ramp. These are hand-drawn isometric game sprites at their native storage resolution.
- Source: https://github.com/OpenTTD/OpenGFX
- Resources: https://codeload.github.com/OpenTTD/OpenGFX/tar.gz/bdea55136ab72c9acd69c8fc761bd8088398bef1, https://cdn.openttd.org/opengfx-releases/7.1/README.md, https://raw.githubusercontent.com/OpenTTD/OpenGFX/master/LICENSE
- License: GNU GPL v2 (the whole OpenGFX graphics set)
- License evidence: https://cdn.openttd.org/opengfx-releases/7.1/README.md
- License quote: OpenGFX Graphics Base Set for OpenTTD Copyright (C) 2007-2016 by the OpenGFX team ... you can redistribute it and/or modify it under the terms of the GNU General Public License version 2 as published by the Free Software Foundation.
- Natural record: One sprite-sheet PNG file as committed in sprites/png/<category>/ (e.g. terrain/bare-13-temperate.png, 1510x49; houses/arctichotel.png, 280x160). Each file is one authored, separately versioned image object.
- Estimated samples: 530
- Estimated primary values: 40,000,000
- Estimated download bytes: 11,690,752
- Estimated primary bytes: 40,000,000
- Decode path: Pure stdlib. curl the pinned codeload tar.gz (about 11.7 MB). tarfile reads it. Keep sprites/png/**/*.png with IHDR bit depth 8 and colour type 3, and require the PLTE md5 to equal the pinned shared palette. Inflate the IDAT chunks with zlib and undo the PNG scanline filters 0-4 (1 byte per pixel), then emit the indices row-major. Probe: 4 files decoded this way, all 8-bit colour type 3 with the identical PLTE (md5 prefix bc4e7548, 256 entries).
- Novelty kind: new_source
- Measurement type: palette_indexed_texture
- Instrument line: openttd_ttd_dos_palette_8bpp_sprites
- Archive collection: github_openttd_opengfx
- Novelty evidence: novelty.py --terms opengfx openttd sprite: no match in recipes, registry, ledger, downstream or downstream_registry. --type palette_indexed_texture has one member (freedoom_v0130_wad_palette_index_textures_u8, Doom WAD wall patches and flats: dense, tiled first-person textures with almost no transparency), so the type is thin. --archive github_openttd_opengfx: 0. OpenGFX is a different engine, palette, projection (isometric sprites) and authoring process, and its byte statistics differ strongly from Freedoom's dense textures: probe H0 is 0.4-2.6 bits, 73-97% of pixels repeat their neighbour, and zlib ratios are 5-26x.
- Homogeneity: One project, one fixed 256-colour palette verified identical across sampled files, and one authoring convention (index 0 transparent, 255 template framing, 8bpp only). Every category comes from the same art pipeline. Exclude sprites/source/ (layered sources and templates) and anything that is not colour type 3 / 8-bit. The builder must fail if any kept PNG's PLTE differs from the pinned palette (the FAA per-sheet palette failure mode).
- Risks: (1) The white 255 template framing and index 0 transparency make up a large share of the pixels (49% and 25% in the terrain probe). That is native to the files but low-information, and the AfricanManagerFaces sheets are 97% runs. (2) Strict v2 could match it to another run-heavy categorical u8 family (segmentation masks, game tilemaps, babyai grids). The ramp-ordered palette indices with dithered shading should differ, but that is unproven. (3) The license is GPL-2.0 (copyleft). The corpus already accepts GPL-covered material (librequake notes, others), but a judge may weigh it. (4) The value count is extrapolated from 30 HEAD-sampled PNG sizes (mean 14.3 KB compressed) and compression ratios: about 20-80M values.
- Probe evidence: Treeless clone (--filter=blob:none) at bdea5513 lists 530 PNGs under sprites/png (terrain 145, AfricanManagerFaces 80, industries 60, trains 51, houses 45, infrastructure 44, trees 31, ...). HEAD on 30 evenly spaced raw files: 429,083 B in total, mean 14,303 B. The codeload tar.gz of the pinned commit answered HTTP 200 with 11,690,752 B. Four PNGs were decoded (terrain bare-13-temperate 1510x49, houses arctichotel 280x160, trains arctic_CS2400_28px 247x24, faces 891 92x119): all colour type 3 / 8-bit with the same PLTE md5 bc4e7548. Stats: H0 2.53/2.49/2.58/0.37 bits, zlib ratio 5.7/8.9/5.3/25.7.

Proposed by the autocollect scout on 2026-12-23 (transcript `.data/pipeline/logs/scout_8bit/scout.20261223_161038_297887.jsonl`).
