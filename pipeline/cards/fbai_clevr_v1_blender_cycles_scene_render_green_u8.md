# CLEVR v1.0 (Johnson et al. 2017, CVPR; Stanford / Facebook AI Research, CC BY 4.0): Native 8-bit Path-Traced Synthetic Scene Renders. Blender Cycles renders of 3-10 primitive objects (rubber and metal cubes, spheres, cylinders) under randomized lights and camera jitter, with Monte-Carlo sampling noise. Each image is a 480x320 RGBA PNG; alpha is constant 255. Green channel only; R and B are siblings and are not emitted. Row-major as stored. One complete rendered image per sample, about 700 images taken at an even stride (about every 21st) over the 15,000 val-split renders, range-fetched as individual members of CLEVR_v1.0.zip. UInt8

- Candidate id: `fbai_clevr_v1_blender_cycles_scene_render_green_u8`
- Width: uint8
- Quantity: Per-pixel 8-bit display value (green channel) of a path-traced Blender Cycles render. This is the stored output of a computer-graphics renderer (soft shadows, specular metal reflections, and stochastic sampling noise on a grey studio backdrop), not a camera photograph.
- Source: https://cs.stanford.edu/people/jcjohns/clevr/
- Resources: https://dl.fbaipublicfiles.com/clevr/CLEVR_v1.0.zip
- License: CC BY 4.0
- License evidence: https://cs.stanford.edu/people/jcjohns/clevr/
- License quote: All data is released under the Creative Commons CC BY 4.0 license.
- Natural record: One rendered image, the PNG member CLEVR_v1.0/images/val/CLEVR_val_NNNNNN.png: 480x320 = 153,600 green values per sample. No concatenation.
- Estimated samples: 700
- Estimated primary values: 107,520,000
- Estimated download bytes: 150,000,000
- Estimated primary bytes: 107,520,000
- Decode path: The zip is Zip64: 19,021,600,724 bytes, 100,015 entries, central directory 12,439,216 bytes at offset 19,009,161,410, and it accepts byte ranges. download.sh range-fetches the central directory, reads each chosen member's local-header offset (from the Zip64 extra field when it is 0xFFFFFFFF), and range-fetches the local header plus the compressed data, about 190 KB per member. The build is stdlib only: raw-deflate inflate (zlib wbits=-15) of the member, check CRC32 against the central directory, parse the PNG, inflate IDAT, unfilter with bpp=4 (colour type 6, depth 8), and take bytes at offset 1 with stride 4. It should require IHDR 480x320 depth 8 colour type 6 and alpha == 255 everywhere.
- Novelty kind: new_source
- Measurement type: path_traced_synthetic_scene_render
- Instrument line: Blender 2.78 Cycles path tracer (CLEVR generation script)
- Archive collection: dl_fbaipublicfiles_clevr
- Novelty evidence: novelty.py --terms clevr: no recipe, registry or ledger hits. --type path_traced_synthetic_scene_render --archive dl_fbaipublicfiles_clevr: 0 matches for each. The nearest vocabulary types are game_engine_rendered_frame (hf_pdoom_coinrun procgen RGB sprite frames), video_frames (blender_open_movies_yuv420_u8, compressed-video CG frames), rendered_gbuffer (Hypersim normals f16, BOP depth u16) and rendered_icon_rgba (emoji). None is a still, uncompressed, path-traced physically based render with Monte-Carlo noise on a uniform studio backdrop. I label it new_source rather than new_modality because CG-rendered imagery is already partly represented.
- Homogeneity: One generator (the CLEVR Blender 2.78 Cycles script), one resolution (480x320), one lighting and material vocabulary, one split (val). Only the green channel is emitted; alpha is constant and dropped. Every member is a deflated PNG of about 180-210 KB.
- Risks: Strict v2: this is an image-like u8 family (probe H0 6.3 bits, xz 2.8x), so it could land near a camera-frame family (smooth grey field plus noise). Path-tracing noise and the flat backdrop are the distinguishing features. The images are synthetic, but they are the dataset's real published renders, not local numericization. download.sh must not fetch the 19 GB zip, only the central directory and the chosen members; the server returns 206 for ranges. The build should verify each member's CRC32.
- Probe evidence: 2026-12-25: HEAD on CLEVR_v1.0.zip → HTTP 200, content-length 19021600724, accept-ranges bytes. Range GET of the last 64 KiB → EOCD plus Zip64 record (100,015 entries, CD 12,439,216 bytes at offset 19,009,161,410). Range GET of the first 300 KB of the CD → 2,632 entries parsed, members such as CLEVR_v1.0/images/test/CLEVR_test_003360.png (method 8, about 190-200 KB compressed). Range-fetched that one member (about 200 KB), inflated it, and decoded the PNG with stdlib: 480x320, depth 8, colour type 6. G channel has 231 distinct values, H0 6.34, top values 106/105/107, xz 2.82x. Alpha is a single value, 255. The licence sentence is on the official CLEVR page.

Proposed by the autocollect scout on 2026-12-25 (transcript `.data/pipeline/logs/scout_8bit/scout.20261225_075236_930253.jsonl`).
