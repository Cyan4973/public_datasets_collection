# LibreQuake v0.09-beta (BSD-3 free Quake-engine game content): Compiler-Baked Monochrome Lightmap Luxels (BSP LIGHTING lump, 8-bit light level per 16-texel luxel) per Compiled Map, UInt8

- Candidate id: `librequake_v009_bsp_baked_lightmap_u8`
- Width: uint8
- Quantity: Baked static illumination level (0-255) per lightmap luxel, computed by the map light compiler (ericw-tools style radiosity/shadowing with lightstyles). Per-face rectangular luxel blocks laid out in face lightofs order, as stored in the BSP LIGHTING lump (lump index 8).
- Source: https://github.com/lavenderdotpet/LibreQuake
- Resources: https://github.com/lavenderdotpet/LibreQuake/releases/download/v0.09-beta/full.zip
- License: BSD-3-Clause
- License evidence: https://raw.githubusercontent.com/lavenderdotpet/LibreQuake/HEAD/docs/README-IMPORTANT-LICENCE-INFO
- License quote: bsd3 is permissive and is what all the models textures and sounds are under / gpl2 is more restrictive and just applies to the quakec, progs.dat and pop.lmp
- Natural record: One compiled map (.bsp). Sample = that map's entire LIGHTING lump. 13 deathmatch maps (lqdm1-13) are stored loose in full/id1/maps/, and about 39 single-player maps (episodes e0-e4 + misc sources) sit inside full/id1/pak0.pak and pak1.pak (Quake PACK format). Brush-model b_*.bsp files have no meaningful lighting and are excluded.
- Estimated samples: 50
- Estimated primary values: 15,000,000
- Estimated download bytes: 115,678,161
- Estimated primary bytes: 15,000,000
- Decode path: curl the pinned release zip (115,678,161 bytes). Python zipfile reads full/id1/maps/lqdm*.bsp and full/id1/pak0.pak / pak1.pak. PACK parsing: 'PACK' magic, dir offset/len, 64-byte entries (56-byte name, offset, size); take maps/*.bsp. BSP header: int32 version 29 (or 'BSP2'/'2PSB') + 15 (offset,length) lumps. Slice lump 8 (LIGHTING) and write it verbatim as uint8. Optionally sanity-check against lump 7 (faces) lightofs values. All stdlib. Ignore the .lit coloured RGB sidecars, which would be interleaved triplets.
- Novelty kind: new_modality
- Measurement type: baked_lightmap
- Instrument line: quake_bsp29_light_compiler
- Archive collection: librequake_github_releases
- Novelty evidence: novelty.py --url github.com/lavenderdotpet/LibreQuake matches the host only (47 unrelated GitHub recipes). --terms librequake/lightmap: no matches. --type baked_lightmap --archive librequake_github_releases: no same-type or same-archive members. No game-engine baked-illumination family exists in the local recipes or the downstream 8-bit list. The nearest graphics families are rendered_gbuffer (Hypersim normals f16), game_engine_rendered_frame (CoinRun RGB, pending), pbr_texture_map (roughness/normal/displacement) and hdr_radiance_image. None is a per-face blocked luxel field. Freedoom (the pipeline's sfx source) is a different project; LibreQuake only reuses its docs.
- Homogeneity: Single quantity (monochrome light level), one engine format (Quake BSP LIGHTING lump), one release, one compiler toolchain. Deathmatch and single-player maps come from the same build pipeline (compile_maps.py). If a map is BSP2, the lump semantics are identical. Do not mix in the coloured .lit RGB data or miptex palette indices; textures are shared across maps and would duplicate.
- Risks: (1) Breadth: the probe lump (lqdm11) has H0 7.58, zlib 1.24x, lzma 1.50x and delta entropy 5.93. It is fairly noisy, with spikes at 255 (overbright, 3.9%) and 0 (3.0%), so zlsim might find an 8-bit image family (e.g. SEVIR VIL, NAIP or Magellan) within threshold. The short per-face block structure (median about 60 luxels per face) is the main differentiator. (2) Sample count is about 50 maps, fewer than ideal but the whole natural population. Total about 10-25 MB. (3) The single-player maps are inside deflated paks (38 MB and 36 MB compressed), so the builder must download the whole zip; the probe could only verify the loose DM maps. (4) The license file names 'models textures and sounds' explicitly. Maps fall under BSD-3 by elimination, since only QuakeC/progs.dat/pop.lmp are GPL2. A judge may ask for this to be stated. (5) A baked lightmap is compiler-generated (simulation output), comparable to rendered frames, not a measured sensor.
- Probe evidence: gh api releases: v0.09-beta full.zip is 115,678,161 bytes. A range read of the zip central directory listed full/id1/pak0.pak (94.7 MB uncompressed), pak1.pak (100.6 MB) and 13 loose lqdm*.bsp (377 KB-2.6 MB) with some .lit sidecars. The repo has 39 single-player .map sources (e0 9, e1 8, e2 7, e3 7, e4 8) plus 5 misc, and build_releases.json puts maps_e0/maps/maps_dm in the full release. A ~181 KB range-fetched deflate entry for lqdm11.bsp was inflated: BSP version 29, LIGHTING lump 122,736 bytes, faces lump 41,700 bytes (2,085 faces), all 256 codes used, H0 7.578, zlib-9 1.238, lzma 1.497.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_8bit/scout.20261216_001329_920288.jsonl`).
