# Freedoom v0.13.0 palette-index wall patches and flats uint8 development

## Outcome

`freedoom_v0130_wad_palette_index_textures_u8` is accepted. It holds the engine-native 8-bit PLAYPAL palette indices of the hand-authored wall patches and floor/ceiling flats in the Freedoom v0.13.0 Phase 2 IWAD (`freedoom2.wad`). Each graphic lump is one sample, and the two lump layouts are kept as two homogeneous series.

No palette-indexed image family exists in the local corpus or downstream. The nearest families are RGB game frames (CoinRun), RGBA emoji, PBR maps, baked lightmaps and class-code rasters. Strict v2 measured the recipe as OK.

## Source and rights

- Source: GitHub release asset `https://github.com/freedoom/freedoom/releases/download/v0.13.0/freedoom-0.13.0.zip`
  - tag v0.13.0 = commit `cfb8644b1a8dc7d7d2177e6a892ccaa2922bdaae`
  - 24,143,781 bytes, sha256 `3f9b264f3e3ce503b4fb7f6bdcb1f419d93c7b546f4df3e874dd878db9688f59` (pinned at first download, because GitHub publishes no digest for this asset)
- Member used: `freedoom-0.13.0/freedoom2.wad`
  - 28,787,748 bytes, CRC-32 `0x68a76eb5`
  - sha256 `a8772e088847032510d97ba2312406a6998f21cbab44d4ff10696faa9c0ecd4b`
- License: BSD-3-Clause. `COPYING.adoc` at the tag commit is checked against git blob `57a9f63e95a8f66ac4edc7aa9d446f4297176355` and covers all Freedoom project content.
- Provenance: `scripts/lump_inventory_v0.13.0.tsv` has one row per `patches/*.png` and `flats/*.png` at the tag (1,299 rows). 90 lumps are excluded as a precaution:
  - 88 because their lineage includes Sodaholic/Blastfrog, the contributor whose sound claims failed in the deferred SFX attempt;
  - FLAT8, on a reviewer's doubt;
  - F_SKY1, a placeholder.

## Shape and conversion

- **Patches** (`patch_post_pixels_u8`, natural record `wad_patch_lump`): the Doom picture format is decoded. The emitted bytes are the post pixels in stored column-post order, which equals column-major order of the opaque pixels. The header, column offset table, post headers, pad bytes and transparent gaps are not emitted, and a malformed patch fails the build.
- **Flats** (`flat_pixels_u8`, natural record `wad_flat_lump`): the 4,096-byte row-major 64×64 lumps, unchanged.
- **Dedup policies**, applied in WAD order:
  - inventory exclusions;
  - only the first frame of each vanilla animation is kept;
  - patches used only by SW2 switch states are dropped;
  - constant samples are dropped;
  - exact duplicates are dropped;
  - flats that copy a kept 64×64 patch are dropped;
  - same-size aligned near-twins with recolour-aware purity ≥ 0.75 are dropped.

## Accepted output

| series | samples | values (bytes) | median | min | max |
|---|---|---|---|---|---|
| `patch_post_pixels_u8` | 746 | 6,477,948 | 8,192 | 19 | 33,728 |
| `flat_pixels_u8` | 104 | 425,984 | 4,096 | 4,096 | 4,096 |

- Total: 850 samples and 6,903,932 bytes; the overall median is 5,714.5 values.
- Patch drops: 24 inventory, 6 zero-size markers, 44 animation/switch, 12 constant, 57 exact duplicates, 169 near-duplicates.
- Flat drops: 64 inventory, 6 zero-size markers, 6 animation frames, 2 constant, 52 copies of a patch, 12 near-duplicates.
- 59 patches have fewer than 1,000 values (plaques, decals, trims). They are kept as natural records.
- Strict v2: verdict OK.
  - Patches: nearest `adcp_correlation_magnitude_u8`, fdist 0.313, gap -5.1%.
  - Flats: nearest `google_fonts_ofl_font_binaries`, fdist 0.386.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** I ran it myself and it exited 0. It re-checked 290 drops, and the near-twin maxima are 0.743 (bytes) and 0.749 (canvas).
- **build.sh:** reads only `.data/downloads`. No script makes a network call or holds credentials.
- **Independent decode** (`/tmp/autocollect/<id>/render.py`): all 850 samples are byte-identical to the opaque pixels in column-major order (patches) or the raw lumps (flats).
- **Visual check:** I rendered 32 random patches, 32 random flats and all 59 small patches through PLAYPAL. They are coherent texture art.
- **Value use:** 246 of 256 indices are used, and the top value has a 2.9% share.
- **Numeric behaviour:** all 15 PLAYPAL ramps get strictly darker at every step. In patches, 33.5% of adjacent pixel pairs are equal and 34.8% are same-ramp steps, 85% of them within ±3. The byte is a mixed code, as the README says: the ramp is a nominal hue and the position in the ramp an ordinal shade. That fits the accepted class-code and palette-code u8 precedents (segmentation labels, `noaa_goes_abi_flood_dcom_water_detection_u8`).
- **Rights:** through the GitHub API I listed the 66 post-tag commits touching `patches/` and `flats/` and read every "replace" commit and PR (#1504/#1505, #1417, #1542, #1543, DOSW*). All give artistic or mapping motives. An issue search for copyright, non-free and similarity terms found only #1158 (fixed before the tag), #102 (fixed in 2014) and #1653 (a general AI-policy debate that names no asset).
- **Novelty:** I ran `novelty.py` through a `/tmp` wrapper, because one recipe's malformed URL crashes the URL check; the only freedoom match is the candidate itself. The type, instrument and archive checks each return 0. None of the 265 downstream u8 families is palette-indexed art.
- **Known residual:** the near-twin check compares only same-size, aligned images, so it misses some duplicates:
  - 7 exact mirror pairs, e.g. CARLLF1/CARLRT2 and DOOR2_5/DOOR2_5L;
  - 3 near-mirror pairs;
  - 2 cyclic shifts (AQLITE01/05, AQLITE02/06);
  - crop or tiling containments, e.g. RW47_2 inside RW47_1, DRSIDE* inside DRFRONT, and RW23_2 being flat RROCK15 stacked twice.

  Greedy attribution counts 43–52 samples, 2.5–3.0% of bytes. Each one is a separately authored WAD lump, and the share is small, so it is accepted as is. A future rebuild could add flip-aware and line-containment dedup.
- **Volume:** 6.9 MB is the whole eligible population. It is the same scale as accepted u8 families such as `bam_read_mapq_u8` (6.2 MB) and `movebank_bas_gls_light_level_u8` (7.1 MB), and well above the floors.
