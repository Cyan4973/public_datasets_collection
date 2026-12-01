# Noto Color Emoji 2D 128px RGBA uint8 development

## Outcome

Accepted `github_noto_emoji_2d_png128_rgba_u8`. The recipe stores the decoded 8-bit straight-alpha RGBA pixels of Google's Noto Color Emoji **2D** artwork. It takes one 128x128 raster per default-tone emoji sequence from `googlefonts/noto-emoji` at commit `99701e07d3d1fe1bdbcdb14964547f0fd592966f` ("Fix png renders #590", 2026-10-26).

The material is flat-filled vector illustration rasterized at 128 px. It has large uniform colour regions, anti-aliased alpha edges and a transparent background.

- The nearest accepted relative is `github_fluentui_emoji_3d_render_rgba_u8`: Microsoft's ray-traced 3D renders at 256 px, by a different artist and pipeline. The two remain separate families.
- Novelty kind: `new_content_same_modality`. This is a second emoji/icon set in the `rendered_icon_rgba` modality, not a new modality.
- zlsim breadth: OK. The nearest family is downstream `mnist_px_28x28`: feature distance 0.1089, and its compressor loses 20.0% on these samples. Fluent 3D sits at distance 0.1277 with 27.9% loss.

This acceptance follows one repair cycle. The first build kept all 3,728 blob-distinct files, but 2,030 of them (54%) were skin-tone recolourings that share an alpha mask with their base. The repair dropped those, following the precedent of the accepted Fluent recipe.

## Source and rights

- Source: `https://raw.githubusercontent.com/googlefonts/noto-emoji/<commit>/2D/png/128/<name>`. No GitHub API is used.
- Inventory: `scripts/files.tsv` (1,711 rows, git blob SHA-1 per file) and `scripts/excluded.tsv` (2,076 rows with reason and `same_as`). Both were frozen from `git ls-tree` of the pinned commit by `scripts/discover.sh`.
- Download: 8,370,321 PNG bytes for the kept files, plus README.md and 2D/svg/LICENSE. Each file must match its pinned git blob SHA-1.
- Licence: Apache-2.0 for the image resources.
  - README.md at the commit (blob `3eb01a84...`): "Tools and most image resources are under the Apache license, version 2.0". The only named exception is `third_party/region-flags` (public domain), which this recipe does not use.
  - `2D/svg/LICENSE` (blob `230517d8...`): "Copyright 2013 Google, Inc. ... Licensed under the Apache License, Version 2.0". This covers the source artwork the PNGs are rendered from.
  - The README's link targets the root LICENSE, which holds OFL-1.1, also permissive.
  - `download.sh`, `build.sh` and `verify.sh` all re-check the blob ids and the licence sentences.

## Shape and conversion

Each natural record is one `emoji_u<codepoints>.png` (128x128, 8-bit, colour type 6, non-interlaced). The pure-stdlib decoder does the following:

1. Checks every chunk CRC, requires IHDR first, and forbids PLTE, tRNS and unknown critical chunks.
2. Requires a consecutive IDAT run and a complete zlib stream that inflates to exactly 128x513 bytes.
3. Undoes filters 0-4 with bpp = 4.
4. Writes R,G,B,A interleaved, top row first: 65,536 uint8 values per sample.

Stored RGB and straight alpha are kept unchanged.

Selection from the 3,787 entries of `2D/png/128`:

| group | files |
|---|---:|
| kept, no skin-tone modifier | 1,698 |
| kept, tone-only representative (first in name order; `emoji_u1f3fb` and 12 mixed-tone two-person sequences) | 13 |
| excluded `skin_tone_variant` (MOD 1f3fb-1f3ff recolourings) | 2,017 |
| excluded `hyphen_named_copy` (same blob as an `emoji_u*` name) | 37 |
| excluded `duplicate_blob_alias` (blob already listed under an earlier name) | 22 |

## Accepted output

- Primary samples: 1,711
- Primary values / bytes: 112,132,096 (uint8)
- Sample size: 65,536 values each (min = median = max)
- Transparent pixel fraction per sample: min 0.095, p10 0.123, median 0.469, mean 0.463, p90 0.702, max 0.934
- Across all pixels: alpha 0 = 46.3%, alpha 255 = 50.6%, intermediate = 3.1%
- Per-sample modal byte: 0 in 1,471 samples, 255 in 217, other values in 23. Modal fraction median 0.480, p90 0.708, p99 0.853, max 0.949; 54 samples (3.2%) exceed 0.8.
- Distinct RGBA colours per sample: min 7, median 200, max 3,740
- RGB is 0 under every alpha-0 pixel in 1,695 samples; 16 samples keep stored nonzero RGB there.
- PNG Software tags: 1,696 `Adobe ImageReady`, 15 untagged (re-rendered with resvg in commit 99701e07)
- Format exclusions: 0; duplicate decoded rasters: 0
- Aggregate SHA-256 over `<name>\t<sha256>` lines: `921b79c0caec54d96060c8bc0a5b0bfd37ed0bd0658ca8daf100f0a1d7c36468`

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, re-run by the judge: selftest ok (33 cases), licence ok, selection re-derived (`selection_ok`), and all 1,711 samples re-decoded by the independent verifier and byte-compared. The aggregate SHA-256 matches the pin.
- Independent decode: a judge-written stdlib decoder matched 40/40 random samples byte for byte and by SHA-256.
- Selection completeness: a depth-1 blobless fetch of the pinned commit lists 3,787 entries under `2D/png/128`. Their names equal the union of `files.tsv` and `excluded.tsv`, with 0 blob mismatches. README.md and 2D/svg/LICENSE blob ids match the pins.
- Bytes: all four channels use all 256 values. Among semi-transparent pixels, RGB exceeds alpha in about 80% of cases, which confirms straight alpha.
- Near-duplicates:
  - 1,409 distinct alpha masks. The 48 shared-mask groups (350 samples) are design families with different colour content: 103 square buttons, 41 round faces, 28 moon phases.
  - None of the 108 gender-variant pairs shares an alpha mask. They are distinct drawings and are kept, as in the Fluent precedent.
- Homogeneity: the 15 resvg re-renders (all smiley faces) have about 3-4x more distinct colours than ImageReady faces (median 1,592 vs 413), consistent with smoother gradient rasterization. They keep the same artwork, size, pixel format and alpha convention, are tagged per sample in the index, and make up 0.9% of samples. Tolerated.
- Fill: the zlsim mode_share warning (0.8647) is the source's stored RGBA 0,0,0,0 transparent background, not padding. Population levels (54 samples above 0.8, max 0.949) match the accepted Fluent family (59 above 0.8, max 0.903).
- Rights: the judge read the README licence section and 2D/svg/LICENSE at the pinned commit. No country-flag pairs are kept, so the third-party carve-out does not apply. No credentials in any script; no personal data.
- Novelty: `novelty.py --url github.com/googlefonts/noto-emoji` found only this draft. The `noto` term hits are unrelated substrings, and there is no downstream match. Breadth keys share `measurement_type` only with the accepted Fluent 3D emoji family, so the label is `new_content_same_modality`.
- Volume: the driver's 134.9 MB figure is the total `.data` footprint. It includes 2,017 unread leftover tone PNGs from the pre-repair download plus 112 MB of samples. A fresh run downloads 8.37 MB.
