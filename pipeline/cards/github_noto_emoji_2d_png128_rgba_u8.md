# Google Noto Color Emoji 2D (Apache-2.0): Vector-Rasterized Flat-Shaded Emoji, 128x128 8-bit RGBA PNG, One Sample per Emoji Sequence, UInt8

- Candidate id: `github_noto_emoji_2d_png128_rgba_u8`
- Width: uint8
- Quantity: 8-bit sRGB R,G,B intensities plus alpha per pixel of flat-filled vector emoji artwork rasterized at 128 px: large uniform colour regions, sharp anti-aliased edges, transparent background
- Source: https://github.com/googlefonts/noto-emoji
- Resources: https://raw.githubusercontent.com/googlefonts/noto-emoji/99701e07d3d1fe1bdbcdb14964547f0fd592966f/2D/png/128/emoji_u1f42a.png, https://github.com/googlefonts/noto-emoji.git
- License: Apache-2.0 (image resources). The root LICENSE file is OFL-1.1, also permissive.
- License evidence: https://raw.githubusercontent.com/googlefonts/noto-emoji/99701e07d3d1fe1bdbcdb14964547f0fd592966f/2D/svg/LICENSE
- License quote: README: 'Emoji fonts (under the fonts subdirectory) are under the SIL Open Font License, version 1.1. Tools and most image resources are under the Apache license, version 2.0.' 2D/svg/LICENSE: 'Copyright 2013 Google, Inc. ... Licensed under the Apache License, Version 2.0'
- Natural record: one emoji PNG in 2D/png/128/ (emoji_u<codepoints>.png); 128x128x4 = 65,536 uint8 values, interleaved RGBA
- Estimated samples: 3,787
- Estimated primary values: 248,184,832
- Estimated download bytes: 22,000,000
- Estimated primary bytes: 248,184,832
- Decode path: Same stdlib PNG decoder as the Fluent candidate: zlib plus unfilter. If any file is colour type 3, expand PLTE plus tRNS to RGBA so every sample has the same pixel format. Reject anything other than 128x128. File list: pin commit 99701e07. `git ls-tree --name-only` gives 3,787 paths under 2D/png/128/, frozen into the recipe. Each file is fetched with curl from raw.githubusercontent.com (~4-6 KB each). I tested this on emoji_u1f42a (camel): colour type 6, H0 2.43, zlib 0.039, mode 0 at 53%. Also emoji_u1f64b_1f3fc_200d_2642: H0 3.76, zlib 0.074, mode 0 at 42%.
- Novelty kind: new_modality
- Measurement type: rendered_icon_rgba
- Instrument line: Google Noto Emoji 2D SVG artwork rasterized to 128px RGBA PNG
- Archive collection: github_googlefonts_noto_emoji
- Novelty evidence: novelty.py --url github.com/googlefonts/noto-emoji with terms noto/emoji: no emoji match anywhere. 'noto' only substring-hits unrelated photon/notebook recipes. No local or downstream family holds vector-rasterized flat illustrations with alpha. It is a different generation process from the Fluent 3D renders: flat fills from an SVG rasterizer rather than ray-traced shading. Order-0 and delta entropy are far lower: H0 2.4-3.8 against 4.5, zlib 0.04-0.07 against 0.27.
- Homogeneity: One producer, one vector art style, one rasterization size (128 px), one pixel format. Only 2D/png/128 is used. The 3D/ renders, the other sizes (32/72/512) and the third_party/region-flags set are excluded.
- Risks: (1) This is the more fragile of the two for byte breadth. Very compressible flat images could land near quickdraw bitmaps, COCO panoptic label maps or Freedoom-style pixel art. RGBA interleaving with alpha ramps should help, but this is unmeasured. (2) If both emoji candidates go forward, the screener may treat them as one family. They are different generation processes and different statistics, and either can stand alone, with Fluent preferred. (3) The license wording is inconsistent: the README points to an Apache ./LICENSE, but the root LICENSE file is OFL. Both are permissive, and 2D/svg/LICENSE (the source art the PNGs are rendered from) is explicitly Apache-2.0. (4) Do not use GitHub API discovery (rate-limited).
- Probe evidence: raw.githubusercontent.com fetches at commit 99701e07d3d1fe1bdbcdb14964547f0fd592966f returned HTTP 200: 3,584 B (camel) and 5,543 B. Both have IHDR 128x128, 8-bit, colour type 6. A blobless clone lists 3,787 files in 2D/png/128, 4,007 in 3D/png/128 and 359 region flags. I checked the README license section and 2D/svg/LICENSE (Apache-2.0) at the pinned commit.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_8bit/scout.20261130_230201_251904.jsonl`).
