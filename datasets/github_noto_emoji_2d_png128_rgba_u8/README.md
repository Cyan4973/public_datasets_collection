# Google Noto Color Emoji 2D, 128x128 RGBA rasters (uint8)

Every default-tone (modifier-free) emoji raster in `2D/png/128/` of
[googlefonts/noto-emoji](https://github.com/googlefonts/noto-emoji) at commit
`99701e07d3d1fe1bdbcdb14964547f0fd592966f` ("Fix png renders #590",
2026-10-26). Each PNG is decoded to its 128x128 8-bit straight-alpha RGBA
raster and written as one raw interleaved `R,G,B,A` uint8 sample
(65,536 values) per emoji or emoji sequence. Skin-tone recolourings are
excluded (see Scope).

The material is flat-shaded vector illustration rasterized at 128 px. It has
large uniform colour regions, anti-aliased edges with alpha ramps, a small
per-image palette, and a transparent background. Over the realized 1,711
samples:

- distinct RGBA colours per image: 7 to 3,740 (median 200);
- transparent share (`alpha_zero_fraction`): 9.5-93.4 %, median 46.9 %,
  10th-90th percentile 12.3-70.2 %, mean 46.3 %;
- RGB is 0 under every alpha-0 pixel in 1,695 samples; 16 samples carry
  some nonzero RGB under alpha 0, kept as stored.

The zero byte is about 47 % of all output bytes. This is not padding: the
source stores the transparent background as RGBA 0,0,0,0 pixels (46.3 % of
all pixels).

## Scope

- **Kept:** the 1,711 entries of `scripts/files.tsv`, in name order. These
  are `emoji_u<codepoints>.png` files of `2D/png/128/` at the pinned commit,
  one per distinct git blob, with the skin-tone rule applied:
  - 1,698 files whose codepoints contain no skin-tone modifier
    (MOD = `1f3fb`..`1f3ff`);
  - 13 tone-only shapes, where no modifier-free file exists for the base
    sequence (the codepoints with every MOD removed). The first file of the
    base in name order is kept: `emoji_u1f3fb.png` and 12 mixed-tone
    two-person sequences (couple with heart, kiss, holding hands, handshake,
    bunny ears and similar) such as
    `emoji_u1f9d1_1f3fb_200d_2764_200d_1f9d1_1f3fc.png`.
- **Excluded** (`scripts/excluded.tsv`, 2,076 of the 3,787 entries in the
  directory; column `same_as` names the file each row duplicates):
  - 2,017 skin-tone recolourings (`skin_tone_variant`, `same_as` = the kept
    file of the same base). They re-colour shared silhouettes: per the
    acceptance review, a median 82.5 % of their bytes equal the default-tone
    base and the alpha channel is almost identical. This follows the
    accepted `github_fluentui_emoji_3d_render_rgba_u8`, which keeps only
    the default-tone render of each skin-tone emoji.
  - 37 hyphen-named files (`u1f645-*`, `u1f937-*`, `u1f9ee.png`). Each is
    the same git blob as its `emoji_u*` counterpart.
  - 22 `emoji_u*` aliases whose blob already appears under an earlier name.
    Examples: the six `emoji_u1f3c2*` snowboarder skin-tone names share one
    image, and some family sequences share a blob too.
- **Never fetched:** `3D/` (Noto 3D renders), the 32/72/512 px sizes,
  `2D/svg`, `third_party/region-flags`. The flag sequences are not in
  `2D/png/128` at all.
- **Pixel-format policy:** only 128x128, 8-bit, colour type 6, non-interlaced
  PNGs are decoded. Any other format would be excluded and listed in
  `filtered/<id>/ingest_stats.json`. It is never palette-expanded or
  converted, so pixel formats are never mixed. The IHDR census that `download.sh`
  writes (`png128_census.json`) shows all 1,711 kept files in this format, so
  nothing was excluded.
- **Duplicates:** a decoded raster identical to an earlier one is skipped
  and listed.

The file list was frozen with a blobless clone and `git ls-tree`. See
`scripts/discover.sh`, which reproduces both TSVs exactly (blob
de-duplication, then the skin-tone rule). The GitHub API is not used.
PNGs of excluded names that an earlier, wider version of the list left in
the download directory are ignored by `download.sh` (not fetched, not
counted in the census, not read by the build).

## Generation process and homogeneity

All samples are one artwork family, the Noto Color Emoji 2D set, at one size
and in one pixel format. Nearly every PNG carries a tEXt
`Software: Adobe ImageReady` tag. Commit 99701e07 re-rendered 15 broken
emoji with resvg 0.49.0, and those files carry no tag. The per-file tag is
recorded as `png_software_tag` in the index and counted in
`ingest_stats.json`.

The nearest accepted neighbour is the Microsoft Fluent 3D emoji family
(`github_fluentui_emoji_3d_render_rgba_u8`, accepted), which holds 256 px
ray-traced 3D renders with soft shading. This set is flat 2D vector
artwork at 128 px, from a different artist and pipeline. The two are
separate families and must not be merged; both keep default tones only.

## Licence

Apache-2.0 for the image resources:

- README "License" section at the pinned commit: "Tools and most image
  resources are under the Apache license, version 2.0."
- `2D/svg/LICENSE`, the source artwork: "Copyright 2013 Google, Inc. ...
  Licensed under the Apache License, Version 2.0".

The README link points to `./LICENSE`, which actually holds the OFL-1.1 font
licence. Either reading is permissive.

`download.sh` fetches both files at the pinned commit and checks their git
blob SHA-1 and the licence sentences. `build.sh` and `verify.sh` re-check the
local copies.

## Scripts

- `download.sh` fetches the licence files, then the PNGs from
  `raw.githubusercontent.com/googlefonts/noto-emoji/<commit>/2D/png/128/`.
  It uses one curl process per pass (`--config`, `--parallel-max 4`,
  keep-alive, `--retry-all-errors`). After each pass, every `*.part` file
  is checked against:
  - its pinned git blob SHA-1, which fixes content and size;
  - the PNG signature;
  - chunk CRCs;
  - IHDR being the first chunk;
  - the absence of unknown critical chunks;
  - the stream ending at IEND.

  Valid files are promoted and invalid ones are deleted. Up to 3 passes run,
  then a final strict check. Re-runs fetch only missing files. About 8.4 MB
  for the kept files.
- `build.sh` runs the self-test and the licence check, then
  `scripts/noto.py build`. That command decodes each PNG with a strict
  pure-stdlib decoder:
  - CRC-checked chunks and a consecutive IDAT run;
  - no PLTE or tRNS chunk;
  - a complete zlib stream;
  - an inflated length of exactly 128x513;
  - filters 0-4 undone.

  It then writes `samples/<id>/noto_2d_emoji_rgba_u8/emoji_u<cps>.bin`, the
  index, and `filtered/<id>/ingest_stats.json`.
- `verify.sh` runs the self-test and the licence check, then
  `scripts/noto_verify.py`. The verifier uses independent code (its own
  chunk walker, a flat-buffer unfilter, per-pixel statistics). It:
  - re-decodes every PNG and byte-compares each sample;
  - re-derives the whole file selection from the frozen ls-tree data in
    `files.tsv` + `excluded.tsv` (1,711 + 2,076 = 3,787 entries; every
    reason and `same_as`; no kept name with a tone modifier except the 13
    representatives; each `skin_tone_variant` base keeps exactly one file);
  - re-derives the decode-time exclusion lists;
  - checks every index field and statistic;
  - checks the sample directory and the manifest counts;
  - checks the aggregate SHA-256.
- `scripts/selftest.py` round-trips synthetic RGBA PNGs through both
  decoders: filters 0-4 fixed and mixed, split IDAT, and ancillary chunks.
  It also checks that out-of-scope inputs (another geometry, colour type 2,
  interlaced) and 9 kinds of malformed input are classified correctly.

## Per-sample statistics and fill

Each index row carries:

- `alpha_zero_fraction`: the transparent share (median 46.9 %; only 20 %
  of samples fall in the 42-53 % band the screener expected);
- `alpha_opaque_fraction`;
- `modal_byte_value` and `modal_byte_fraction`;
- `distinct_rgba_colours`;
- `transparent_pixels_with_nonzero_rgb`;
- `high_fill_flag`: the transparent share or the modal byte share is above
  80 %.

Flagged samples are kept, because they are thin glyphs such as keycaps,
digits, small diamonds and triangles, punctuation marks and
walking-person-with-cane sequences. The realized build flags 54 of 1,711
samples (3.2 %); the list is in
`ingest_stats.json`.

Fatal in both build and verify:

- a constant raster;
- a fully transparent raster;
- a raster with fewer than 3 distinct RGBA colours.

## Output

- Series `noto_2d_emoji_rgba_u8`: uint8, shape [128, 128, 4] (row, column,
  RGBA).
- Realized: 1,711 samples, 112,132,096 bytes, from 8,370,321 PNG bytes;
  0 format exclusions, 0 duplicate rasters, 54 high-fill flags. Aggregate
  SHA-256
  `921b79c0caec54d96060c8bc0a5b0bfd37ed0bd0658ca8daf100f0a1d7c36468`,
  pinned in both `noto.py` and `noto_verify.py`.
