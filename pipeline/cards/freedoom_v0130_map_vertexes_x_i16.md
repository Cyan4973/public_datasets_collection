# Freedoom v0.13.0 (BSD-3-Clause free-content Doom-engine game): Vanilla Binary Level Geometry, VERTEXES Lump X Coordinates (signed 16-bit map units, editor plus node-builder split vertices in lump order) of Every Map in freedoom1.wad (Phase 1, E1M1-E4M9) and freedm.wad (FreeDM deathmatch, MAP01-MAP32), One Map per Sample, Int16

- Candidate id: `freedoom_v0130_map_vertexes_x_i16`
- Width: int16
- Quantity: Vertex X coordinates, in Doom map units, of hand-authored 2D level geometry. These are signed int16 values on a designer grid (mostly multiples of 8/16/32/64), in editor creation order followed by BSP-node-builder split vertices.
- Source: https://github.com/freedoom/freedoom/releases/tag/v0.13.0
- Resources: https://github.com/freedoom/freedoom/releases/download/v0.13.0/freedoom-0.13.0.zip, https://github.com/freedoom/freedoom/releases/download/v0.13.0/freedm-0.13.0.zip, https://raw.githubusercontent.com/freedoom/freedoom/master/COPYING.adoc
- License: BSD-3-Clause
- License evidence: https://raw.githubusercontent.com/freedoom/freedoom/master/COPYING.adoc
- License quote: 'Copyright © 2001-2024 Contributors to the Freedoom project. All rights reserved. Redistribution and use in source and binary forms, with or without modification, are permitted provided that the following conditions are met: ...'. COPYING.txt ships in both release zips.
- Natural record: One level (map marker lump followed by THINGS, LINEDEFS, SIDEDEFS, VERTEXES, SEGS, SSECTORS, NODES, SECTORS, REJECT, BLOCKMAP). The sample is the X member of every VERTEXES entry (int16 x, int16 y) of that map.
- Estimated samples: 68
- Estimated primary values: 170,000
- Estimated download bytes: 35,500,000
- Estimated primary bytes: 340,000
- Decode path: curl both pinned release zips: freedoom-0.13.0.zip, 24,143,781 bytes, members freedoom1.wad (28,795,076 B) and freedoom2.wad; and freedm-0.13.0.zip, 11,331,651 bytes, member freedm.wad (22,218,796 B). Pin sha256. Read freedoom1.wad and freedm.wad from the zips with zipfile. Parse the WAD header ('IWAD'/'PWAD', numlumps, dir offset) and the 16-byte directory entries with struct. For each map marker (ExMy / MAPxx) followed by the standard lump sequence, read VERTEXES (length a multiple of 4) and unpack '<h' pairs. Emit x values as int16 LE, one sample per map. The y values are a symmetric sibling: omit them or keep them as an auxiliary.
- Novelty kind: new_quantity
- Measurement type: game_level_vertex_coordinates
- Instrument line: freedoom_doom_engine_vanilla_binary_map_lumps
- Archive collection: github.com/freedoom
- Novelty evidence: novelty.py --terms linedef, vertexes, blockmap and 'game level' give 0 hits, and --type game_level_vertex_coordinates gives 0. The existing Freedoom family, freedoom_v0130_wad_palette_index_textures_u8, uses only freedoom2.wad texture lumps (8-bit palette indices). This candidate uses different WAD files (freedoom1.wad, plus freedm.wad from a separate zip) and a different material (vector level geometry). supertux_level_solid_tilemap_tile_ids_u16 (in the pipeline) is a raster tile-ID grid, not vertex coordinates. The only coordinate families at 16 bits are mocap (zenodo_xsens_cymbal_landmarks_i16), which is smooth trajectories.
- Homogeneity: One engine format (vanilla Doom binary VERTEXES), one unit (map units, int16), one project and release. Phase-1 single-player and FreeDM deathmatch maps differ in style but share the generation process. To avoid the same-source-file question, freedoom2.wad maps are left out; adding its 32 maps is optional.
- Risks: (1) Novelty judgment: same release zip as the accepted 8-bit texture recipe, though the source file (freedoom1.wad) and material differ. A strict screener may still call it same-source. (2) Volume is small: about 68 maps x about 2,500 vertices gives about 170k values and 340 KB. That clears the floor, but per-map vertex counts are estimated (the WADs are deflated inside the zips and were not fetched); some small FreeDM maps could fall under 1,000 vertices, and the median should be checked. (3) Strict v2 is unknown. Grid-quantized integers with trailing-zero bit structure and jumpy editor order are plausibly distinct, but not proven. (4) Freedoom is vanilla-compatible, so it should use binary lumps, not UDMF TEXTMAP; the builder must assert this.
- Probe evidence: Central-directory range GETs: freedoom-0.13.0.zip is live (HTTP 200, 24,143,781 bytes) with 11 entries, including freedoom1.wad 28,795,076 B (deflated 10,366,530) and freedoom2.wad 28,787,748 B. freedm-0.13.0.zip is live (11,331,651 bytes) with freedm.wad 22,218,796 B (deflated 8,563,642) and COPYING.txt. COPYING.adoc shows the BSD-3-Clause text. The WAD payloads were not fetched.

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_16bit/scout.20261221_071908_959861.jsonl`).
