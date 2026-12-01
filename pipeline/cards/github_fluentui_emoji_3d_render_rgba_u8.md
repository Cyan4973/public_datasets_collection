# Microsoft Fluent Emoji (MIT): 3D-Rendered Emoji Illustrations, 256x256 8-bit RGBA PNG (straight alpha), One Sample per Emoji, UInt8

- Candidate id: `github_fluentui_emoji_3d_render_rgba_u8`
- Width: uint8
- Quantity: 8-bit sRGB R,G,B colour intensities plus 8-bit alpha (coverage/opacity) per pixel of studio-rendered 3D emoji models: smooth shaded gradients, specular highlights and anti-aliased alpha silhouettes over a transparent background
- Source: https://github.com/microsoft/fluentui-emoji
- Resources: https://raw.githubusercontent.com/microsoft/fluentui-emoji/1ffb34c752ecf5d402f04cfb4b392c77f57c54bc/assets/Grinning%20face/3D/grinning_face_3d.png, https://github.com/microsoft/fluentui-emoji.git
- License: MIT
- License evidence: https://raw.githubusercontent.com/microsoft/fluentui-emoji/main/LICENSE
- License quote: MIT License. Copyright (c) Microsoft Corporation. Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files...
- Natural record: one emoji 3D render PNG (assets/<name>/3D/<name>_3d.png); 256x256x4 = 262,144 uint8 values, interleaved RGBA in row order
- Estimated samples: 1,284
- Estimated primary values: 336,592,896
- Estimated download bytes: 48,000,000
- Estimated primary bytes: 336,592,896
- Decode path: Pure stdlib PNG decoding: chunk walk, zlib inflate of the concatenated IDAT chunks, scanline unfiltering (filters 0-4, bpp=4). I tested this on the pinned grinning_face_3d.png: 256x256, bit depth 8, colour type 6, non-interlaced. Probed values: H0 4.54 bits, delta-4 entropy 1.47, zlib 0.265, lzma 0.146. Mode is 0 (transparent background) at 38%, below the 0.8 fill warning. File list: pin commit 1ffb34c7. A blobless git clone plus `git ls-tree --name-only` lists 1,284 *_3d.png paths, and the builder can freeze that list into the recipe. download.sh fetches each file with curl from raw.githubusercontent.com at the pinned commit (~35 KB each), then checks the PNG signature and IHDR (256x256, 8-bit, type 6). Do not use the GitHub API: it hit its rate limit during probing. Do not use jsDelivr: it refuses this package, which is over its 50 MB limit.
- Novelty kind: new_modality
- Measurement type: rendered_icon_rgba
- Instrument line: Microsoft Fluent Emoji 3D render pipeline (256px RGBA PNG)
- Archive collection: github_microsoft_fluentui_emoji
- Novelty evidence: novelty.py --url github.com/microsoft/fluentui-emoji with terms emoji/icon/fluent: no recipe, registry, ledger or downstream match. 'icon' only hits unrelated ICON-satellite and Voyager entries. novelty.py --type rendered_icon_rgba --archive github_microsoft_fluentui_emoji returns 0 and 0. The nearest vocabulary types are game_engine_rendered_frame (CoinRun 64x64 RGB, no alpha), natural_image_rgb (CIFAR, Met paintings) and hdr_radiance_image (float). None is an alpha-composited CG illustration. The interleaved alpha channel (mostly 0 or 255, with anti-aliased ramps) and the large transparent regions give lane and delta statistics unlike photographs or noisy grayscale rasters, which are the failure shape for 8-bit WEAK.
- Homogeneity: One producer (Microsoft design team), one render pipeline and style, one resolution (256x256), one pixel format (8-bit RGBA, colour type 6). Only the 3D style is collected. The Color, Flat and High Contrast styles are SVG-only and excluded. The 16 skin-tone variant renders come from the same pipeline and can stay or be dropped.
- Risks: (1) zlsim could place it near CoinRun rendered frames or CIFAR natural RGB. Alpha interleaving and transparent backgrounds should separate it, but this is unmeasured. (2) Discovery must not depend on the rate-limited GitHub API. Use a frozen path list at the pinned commit. (3) Paths contain spaces and need URL-encoding. (4) Rendered illustrations, not measurements. They are genuine 8-bit pixel intensities and opacity under the graphics focus domain, but a judge could weigh them as 'synthetic art'. (5) Microsoft emoji designs: the MIT grant covers the repository content, and no separate trademark or asset carve-out appears in the README.
- Probe evidence: Range GET on raw.githubusercontent.com grinning_face_3d.png: HTTP 206. Full-file Content-Length is 38,711 (grinning face) and 30,635 (1st place medal). IHDR is (256, 256, 8, 6, 0) for both. A blobless clone at HEAD 1ffb34c752ecf5d402f04cfb4b392c77f57c54bc lists 12,637 paths, 1,284 of them *_3d.png. The LICENSE file is MIT, Copyright (c) Microsoft Corporation. I decoded the one full file with a stdlib decoder (stats above).

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_8bit/scout.20261130_230201_251904.jsonl`).
