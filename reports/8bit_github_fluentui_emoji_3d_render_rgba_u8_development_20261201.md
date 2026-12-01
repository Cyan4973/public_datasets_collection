# Fluent Emoji 3D render RGBA uint8 development

## Outcome

Accepted `github_fluentui_emoji_3d_render_rgba_u8`. The recipe stores the decoded 8-bit straight-alpha RGBA pixels of Microsoft's Fluent Emoji **3D** style, one 256x256 render per distinct emoji, from `microsoft/fluentui-emoji` at commit `1ffb34c752ecf5d402f04cfb4b392c77f57c54bc` (2026-08-24).

This is the corpus's first set of alpha-composited computer-graphics illustrations. Existing 8-bit image families are natural RGB photos and paintings (`cifar10_pixels_u8`, `met_open_access_paintings_u8`) and RGB game frames (`hf_pdoom_coinrun_procgen_episode_frames_u8`), none with an alpha channel. Nothing local or downstream covers emoji or icons. Novelty kind: `new_source`. zlsim breadth: OK. The nearest family is downstream `quickdraw_bitmap_u8` at feature distance 0.0462, but its compressor loses 40% on these samples, so it is not equivalent.

## Source and rights

- Source: `https://raw.githubusercontent.com/microsoft/fluentui-emoji/<commit>/<path>`. The recipe uses no GitHub API and no jsDelivr.
- Inventory: `sources.tsv` (1,575 rows, git blob SHA-1 per file; file SHA-256 `5aefaa4b...09dc`) and `excluded.tsv` (19 rows with reasons; SHA-256 `4cce635e...930a`), both pinned in `download.sh`.
- Download: 53,809,956 PNG bytes plus the LICENSE (1,141 bytes).
- License: MIT License, Copyright (c) Microsoft Corporation. The LICENSE at the pinned commit has SHA-256 `c2cfccb812fe482101a8f04597dfc5a9991a6b2748266c47ac91b6a5aae15383`. The README at the same commit (792 bytes) has only a description, contacts and the code of conduct, with no carve-out for `assets/`. The MIT grant therefore covers the PNG renders.

## Shape and conversion

Each natural record is one emoji's 3D render PNG (colour type 6, 8-bit, non-interlaced, 256x256). The pure-stdlib decoder does the following:

1. Walks the chunks and checks every CRC.
2. Requires IHDR to equal `(256,256,8,6,0,0,0)`, IDAT chunks to be consecutive, and IEND to be last.
3. Inflates the IDAT data, requiring exactly 256x1025 bytes.
4. Undoes filters 0-4 with bpp=4.
5. Writes R,G,B,A interleaved, top row first: 262,144 uint8 values per sample.

Straight alpha and the stored RGB are kept unchanged. There is no premultiplication, compositing or resampling.

Selection, from the 3,145 3D PNGs at the commit:

| group | files | kept |
|---|---:|---:|
| `assets/<name>/3D/` (no skin-tone variants) | 1,285 | 1,265 |
| `assets/<name>/Default/3D/` | 310 | 310 |
| the five non-default skin tones | 1,550 | 0 |

- The non-default skin tones are recolourings of the same render, so they are excluded.
- `Grinning cat` is byte-identical to `Cat face`, so only `Cat face` is kept.
- 17 `Japanese ... button` files are palette PNGs (colour type 3), and `Keycap 5` and `Ringed planet` are 256x264. These 19 are excluded rather than converted.

## Accepted output

- Primary samples: 1,575
- Primary values / bytes: 412,876,800 (uint8)
- Sample size: 262,144 values each (min = median = max)
- Fully transparent pixel fraction per sample: min 0.012, median 0.528, mean 0.522, p95 0.782, max 0.903
- Per-sample mode value: 0 in 1,477 samples, 255 in 98; 59 samples (3.7%) have a mode fraction of 0.8 or more
- Across all pixels: 0.522 alpha=0, 0.460 alpha=255, 0.018 anti-aliased edge
- RGB under alpha=0: always (0,0,0) as stored
- Unique RGBA colours per sample: min 1,025, median 10,306, max 26,597
- Aggregate decoded SHA-256 (samples concatenated in index order): `b5a13671a07faa6f2c54f47bf436695dce6a50867c2e26dbbefdc0fded7a3670`

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh` re-run by the judge: selftest ok; all 1,575 samples re-decoded with the per-byte reference unfilter and matched exactly.
- Independent decode: a judge-written stdlib decoder matched 10 samples exactly (8 random plus the first and last). All carry sRGB, gAMA and pHYs chunks.
- Selection completeness: a shallow blobless fetch of the pinned commit (12,637 tree entries) reconciles exactly: 3,145 3D PNGs, giving 1,595 none+Default files, minus 1 duplicate blob and 19 excluded, leaves 1,575. Every `sources.tsv` and `excluded.tsv` blob SHA-1 matches the tree.
- Bytes: all channels use all 256 values. In 60 sampled images, 52,881 of 73,884 semi-transparent pixels have RGB greater than alpha, which confirms straight alpha. The minimum of 1,025 unique colours rules out hidden palette-quantized files. zlib-6 ratio per sample ranges from 0.025 to 0.426.
- Near-duplicates: no duplicate rasters. 301 samples share an alpha outline with another sample (rounded-square buttons, round face heads, clock faces) but differ in colour content. About 24 are true recolourings (coloured hearts, circles, squares, books), and each is a distinct Unicode emoji.
- Fill: the transparent background is the stored source alpha of icon assets, not padding added by the recipe. No fill warnings were raised, and the maximum mode fraction is 0.903.
- Rights: the judge read the LICENSE and the README at the pinned commit. No credentials in any script; no personal data.
- Novelty: `novelty.py --url github.com/microsoft/fluentui-emoji` and the emoji/icon terms found no accepted, registry or downstream match; the breadth keys returned 0/0/0. The sibling staging draft `github_noto_emoji_2d_png128_rgba_u8` (unjudged) covers the same kind of material and will be measured against this accepted family.
