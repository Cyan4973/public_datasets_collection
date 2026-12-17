# freedoom_v0130_wad_palette_index_textures_u8

Engine-native 8-bit palette-index pixels of the hand-authored wall patches and
floor/ceiling flats in `freedoom2.wad`, the BSD-3-Clause Freedoom v0.13.0
Phase 2 IWAD. Each wall patch lump and each flat lump becomes one sample.

| series | natural record | content |
|---|---|---|
| `patch_post_pixels_u8` | `wad_patch_lump` | Opaque post pixels of one Doom picture lump between `P_START`/`P_END`, in native column-post order |
| `flat_pixels_u8` | `wad_flat_lump` | The 4096 bytes of one 64x64 flat between `F_START`/`F_END`, row-major as stored |

The realized counts are in `manifest.toml` and in
`filtered/<id>/build_stats.json` after a build.

## Source and pins

- Release asset: `https://github.com/freedoom/freedoom/releases/download/v0.13.0/freedoom-0.13.0.zip`
  - 24,143,781 bytes, last-modified 2024-01-30T03:12:42Z
  - tag `v0.13.0` = commit `cfb8644b1a8dc7d7d2177e6a892ccaa2922bdaae`
- Member used: `freedoom-0.13.0/freedoom2.wad`, 28,787,748 bytes, CRC-32 `0x68a76eb5`,
  read from the zip central directory with a range request at probe time.
  `freedoom1.wad` is not used, because it shares most graphics.
- GitHub publishes no sha256 digest for this pre-2025 asset, so the digests
  were pinned from the first driver download (2026-12-16):
  - zip sha256 `3f9b264f3e3ce503b4fb7f6bdcb1f419d93c7b546f4df3e874dd878db9688f59`
  - `freedoom2.wad` sha256 `a8772e088847032510d97ba2312406a6998f21cbab44d4ff10696faa9c0ecd4b`
  `download.sh` checks the exact size and zip sha256, the member's size and
  CRC-32 (zipfile also re-checks the CRC on inflate), the `IWAD` magic, and
  that `PLAYPAL`, `COLORMAP`, `TEXTURE1`, `PNAMES` and the `P_`/`F_` markers
  are present. build and verify re-check the WAD sha256.
- `COPYING.adoc` at the tag commit is fetched and checked against git blob
  `57a9f63e95a8f66ac4edc7aa9d446f4297176355`.

## Rights

License: `COPYING.adoc` at v0.13.0 applies BSD-3-Clause to all project
content ("Copyright © 2001-2024 Contributors to the Freedoom project. All
rights reserved. Redistribution and use in source and binary forms, with or
without modification, are permitted provided that the following conditions
are met: ..."). Freedoom exists to be a free-content replacement IWAD, and
its submission guide requires original work.

The deferred sibling attempt `freedoom_v0130_dmx_sfx_pcm_u8` failed because
upstream later replaced some files kept at the tag on rights grounds. This
recipe therefore scans per lump, first:

1. **Post-tag history.** The scan used a blob-less clone with head
   `cf61a5218bc958417d9a73151a2af5d4073ee62d` (2026-12-07). It covered all
   55 non-merge commits in `v0.13.0..head` that touch `patches/` or `flats/`,
   reading each commit message and, where one exists, the PR thread (#1543,
   #1417, #1438, #1229, #1414, #1573 and others). Results:
   - 190 files at the tag were later changed, 16 of them by a deletion
     (per-file, `--no-renames`).
   - Every change gives an artistic or technical motive: TNT/Plutonia
     compatibility replacements of placeholders, contrast and tiling fixes,
     Aquatex tweaks, "improved textures" by Cascade, and a CC0 NASA-sourced
     MFLR8_4 that was added as a new flat while the old one was kept.
   - The deletions remove unused patches. `exit3` was renamed to `exitsecr`,
     and `poster1` was removed because no map used it.
   - No commit touching graphics mentions non-free, copyright, licence, id
     Software, Hexen/Heretic, plagiarism or "taken from".
   - `scripts/discover_inventory.py` enforces this. A rights keyword in a
     post-tag commit forces `exclude`, and re-running against a newer head
     fails until the new commits are reviewed.
2. **Issue tracker.** Searched for copyright, non-free, id software, stolen,
   too similar and license:
   - #1158: the Jaws of Defeat `rwdmon*` patches contained Hexen metal.
     They were fixed before the tag by #1159/#1164 (Oct 2023) and #1231/#1239
     (BOSSBACK). Post-tag commit `0bbc19a` only swaps `rwdmon7`/`rwdmon9`
     back into position.
   - #102: the AGM logo used a fan-made Doom font. Fixed in 2014.
   - #528: request to remove CWolf's contributions. Those were sprites and
     levels, not wall art, and the request was declined.
   - #151/#1486 (DSPUNCH) and #1366 (DSDMPAIN) concern sounds only.
3. **Contributor scrutiny.** In the SFX case, Sodaholic (later renamed
   Blastfrog) submitted sounds as self-made that were later shown to be
   derived from other works. Separately, a 2006 "I made it" claim by
   WildWeasel was also found false.
   - The lineage scan follows the 2017 GIF→PNG conversion and the pre-2015
     `patches/<owner>/x.gif` symlink layout (`de-symlinkify: <owner>`
     commits). WildWeasel has no graphics in `patches/` or `flats/`.
   - As a precaution, every lump whose lineage holds a substantive
     Sodaholic/Blastfrog contribution is excluded. That covers lumps he made
     or redrew, and lumps that lived in his directory. Only two one-pixel
     cleanups on other artists' flats (CRATOP1, FLAT10) are not counted.
   - This is not evidence of infringement. No Blastfrog graphic has ever been
     questioned upstream, but his first-person authorship claims cannot serve
     as positive evidence here.
4. **Review doubt.** FLAT8 (PR #1167, merged 2023-10-31) was redrawn to
   replace a suspected copy. Its reviewer still wrote that "the method for
   darkening the corners in the seams is way too close for comfort", so
   FLAT8 is excluded.

`scripts/lump_inventory_v0.13.0.tsv` pins the result: 1,299 rows, one per
`patches/*.png` and `flats/*.png` at the tag. Each row gives the lump name,
git blob, symlink-era owner, content commits, post-tag changes with their
class, the disposition and the reason. There are 90 exclusions (64 flats,
26 patches), including F_SKY1, which is the sky placeholder flat. Two of the
excluded patch rows, SKY2 and SKY3, are not in freedoom2.wad's patch range,
so the build reports 24 patch exclusions. The build
fails if a WAD lump in a patch or flat range has no inventory row.

## Why the byte is an ordinal quantity, not a label

The pixel value is the index into `PLAYPAL` palette 0. Freedoom's palette
(`lumps/playpal/playpal-base.lmp`, which has the same layout as Doom's)
consists of monotone light→dark shade ramps:

| indices | ramp |
|---|---|
| 16-47 | pinks to deep reds |
| 48-79 | tans to browns |
| 80-111 | greys, `#efefef` to `#232323` |
| 112-127 | greens |
| 128-143 | browns |
| 144-151 | dark browns |
| 152-159 | olives |
| 160-167 | yellow to brown |
| 168-191 | reds, `#ffffff` to `#430000` |
| 192-207 | blues |
| 208-223 | oranges |
| 224-231 | yellows |
| 232-239 | dark oranges and umbers |
| 240-247 | dark blues |

0-15 and 248-255 hold assorted singletons. Measured on this WAD's `PLAYPAL`
(luma 0.299R+0.587G+0.114B), all 15 ramps get strictly darker at every step,
for example grey 80→111 goes from luma 239 to 35 and red 168→191 from 255 to
20. Adjacent indices within a ramp are adjacent shades, so artists dither and
shade by moving up and down a ramp.

The renderer does arithmetic on the same index. The `COLORMAP` lump (34×256,
generated by `lumps/colormap/colormap` as the nearest palette entry to each
darkened colour) maps index *i* at light level *k* to a darker index. From
the WAD's own COLORMAP (`colormap_ramp_locality` in `build_stats.json`):

- **Never brighter.** At every one of levels 1-31, the target is no brighter
  than the source for 99.6–100% of the 256 indices.
- **Same ramp at first, merging later.** At level 1, 93.5% of ramp indices
  map into their own ramp. The share falls to 80.6% at level 4, 66.8% at
  level 8, 38.4% at level 16 and 0% at level 31: deeper darkening merges ramps
  into the shared dark browns, greys and black entries. Over levels 1-31 it is
  41%.

The byte is therefore a mixed code, and the README does not claim more. The
ramp an index falls in is a nominal hue choice. Its position within the ramp
is an ordinal shade level, and the engine's light tables operate on that
level. The palette itself is not emitted.

## Decode

- WAD: `IWAD` magic, `numlumps`, directory offset, then 16-byte entries
  (`filepos`, `size`, `name[8]`). All entries are bounds-checked.
- Ranges: `P_START`/`PP_START` to `P_END`/`PP_END`, and `F_START`/`FF_START`
  to `F_END`/`FF_END`. Zero-size entries and `P1_`/`P2_`/`P3_`/`F1_`/`F2_`/`F3_`
  sub-markers are skipped. Lumps outside the ranges (sprites, menus, status
  bar) are never read as graphics.
- Patch: the header holds `uint16 w, h` and `int16 left, top`, followed by
  `w` × `uint32` column offsets.
  - Each offset must lie inside the lump, after the table.
  - Each post is `topdelta`, `length`, a pad byte, `length` pixels and a pad
    byte. The column ends at `0xFF`.
  - A post must fit inside the lump and inside `h`, and must start below the
    previous one (no overlaps).
  - The DeePsea tall-patch rule is supported: when `topdelta <=` the previous
    absolute top, the two are added.
  - Columns that share an offset are decoded once per column, because the
    record is the image and not the lump encoding.
  - Emitted bytes are the post pixels in native order, which equals
    column-major order of the opaque pixels.
  - Header, offsets, post headers, pads and transparent gaps are not emitted.
  - Any malformed patch fails the build.
- Flat: a lump of exactly 4096 bytes is emitted unchanged. Any other size
  inside the flat range is skipped with a warning.
- `freedoom_wad.py selftest` runs before every build. It encodes synthetic
  pictures and decodes them back: multiple posts per column, transparent
  gaps, shared identical columns, runs over 128, an empty column, and a
  300-row tall patch with relative topdelta. It also checks that six
  malformed lumps are rejected, and checks the similarity measures.

## Near-duplicates and placeholders

Freedoom ships many sibling lumps: animation frames, switch on/off pairs,
TNT/Plutonia compatibility placeholders (8 byte-identical DOSW*, DOBIGTV*,
SAW*SD and so on), and recoloured variants. The policy, in WAD order:

1. **Animations:** keep only the first frame of each vanilla `animdefs`
   cycle (p_spec.c).
   - Flats: NUKAGE, FWATER, SWATER, LAVA, BLOOD, RROCK05-08 and the three
     SLIME cycles, by WAD order.
   - Textures: BLODGR, SLADRIP, BLODRIP, FIREWALL, GSTFONT, FIRELAVA,
     FIREMAG, FIREBLU, ROCKRED, BFALL, SFALL, WFALL and DBRAIN, by `TEXTURE1`
     order.
   - A patch is dropped only when every texture using it is a non-first
     frame.
2. **Switches:** a patch used only by `SW2*` textures with an `SW1*`
   counterpart is dropped. Base wall patches shared with the SW1 texture are
   kept.
3. **Constant** samples (fewer than 2 distinct values) are dropped.
4. **Exact duplicates** (same size and same pixels) are dropped, keeping the
   first.
5. **Wall patches shipped again as flats:** a flat is dropped when it is
   a near-duplicate (rule 6) of a kept 64×64 wall patch's canvas. The first
   real build found 38 flats that were exact copies of 64×64 patches
   (AQF0xx = AQLITE/AQCONC/AQMETL/AQTILE/AQBRIK, MFLR8_1 = W28_8). The
   copies are byte-different only because a patch is emitted column-major and
   a flat row-major. With recolours included, 52 flats are dropped this way.
   The patch is kept.
6. **Near-duplicates:** two same-size canvases, with transparency treated as
   a 257th symbol. The build computes recolour-aware purity,
   Σₐ maxᵦ count(a,b)/n, in both directions. If both directions reach
   **0.75**, the later lump is dropped. Identical drawings and pure palette
   remaps score 1.0; unrelated textures score below 0.2.
   - A cheap edge-map phi of at least 0.35 preselects pairs. The prefilter is
     bypassed whenever the plain pixel equality, a lower bound of purity,
     already reaches 0.75, so the prefilter cannot let a near-twin through.
   - The threshold was first 0.90. On the real WAD that kept 37 pairs that
     shared 85–90% of their bytes (e.g. RP1_1/TP2_1, SW12_2/SW18_5,
     CEIL5_2/TLITE6_4). 0.80 still kept 47 pairs at 70–80%, so the final
     threshold is 0.75.
   - Every pair at or above 0.65 is logged to
     `filtered/<id>/similarity_pairs.tsv`.
   - `verify.sh` recomputes purity for every dropped lump against its kept
     partner, and independently scans **all** kept pairs (see below).

Animated frames outside the vanilla list (for example TNT DOSLVR or DOBLIP)
are kept unless step 5 catches them. They are separate drawings, not
retimings.

## Realized scope (build of 2026-12-16)

| series | samples | values (bytes) | median | min | max | under 1,000 |
|---|---|---|---|---|---|---|
| `patch_post_pixels_u8` | 746 | 6,477,948 | 8,192 | 19 | 33,728 | 59 |
| `flat_pixels_u8` | 104 | 425,984 | 4,096 | 4,096 | 4,096 | 0 |

Total: 850 samples, 6,903,932 bytes.

Patch drops:

| reason | count |
|---|---|
| inventory exclusion | 24 |
| zero-size marker | 6 |
| animation/switch secondary | 44 |
| constant | 12 |
| exact duplicate | 57 |
| near-duplicate | 169 |

Flat drops:

| reason | count |
|---|---|
| inventory exclusion | 64 |
| zero-size marker | 6 |
| animation frame | 6 |
| constant | 2 |
| copy of a wall patch | 52 |
| near-duplicate | 12 |

No flat had a size other than 4096, and no tall-patch posts occur.

The 59 small patches are natural records and are kept, not merged. They are
plaque glyphs (`PL_*`, 19–153 pixels), small decals (BLITB0, YELLOW,
BTNTCRAT) and 8×16 trim strips (W46_37-39).

## Outputs

- `samples/<id>/patch_post_pixels_u8/<lump>.bin` and
  `samples/<id>/flat_pixels_u8/<lump>.bin`: raw uint8.
- `index/<id>/samples.jsonl`: the protocol fields plus `lump_name`,
  `wad_lump_index`, width, height, offsets, `canvas_pixels`, `opaque_pixels`,
  `source_path`, `tag_blob_sha1`, `sha256`, min, max and `distinct_values`.
- `filtered/<id>/build_stats.json`: skip lists by reason, warnings, series
  size distribution (including how many patches are under 1,000 values),
  tall-post count and COLORMAP ramp locality.
- `filtered/<id>/similarity_pairs.tsv`.

## verify.sh

`verify.sh` re-reads `freedoom2.wad` from the zip and does not trust the
extracted copy. It uses its own directory parser and its own 2-D canvas
decoder, which rejects double-written pixels. It then checks:

- every sample equals the canvas's opaque pixels read column-major;
- every flat equals its lump;
- the inventory, animation, switch and constant policies, re-derived
  independently;
- that every eligible lump not emitted has an earlier emitted twin with
  purity of at least 0.75: a same-series predecessor, or, for rule 5, a
  64×64 patch;
- an all-pairs scan of the kept output. No two same-series samples of equal
  length may share 75% or more of their bytes. No two same-size canvases,
  including flats against 64×64 patches, may share 75% or more of their
  union-opaque pixels. On the realized output the maxima are 0.743
  (W32_2/W35_2, bytes) and 0.749 (RW10_3/RW10_4, canvas);
- the index fields, file set, uniqueness, non-constancy, per-series floors,
  and the manifest's `sample_count` and `total_size_bytes`.

## Novelty

`novelty.py` finds no palette-indexed texture type and no
`github.com/freedoom` recipe. The only Freedoom registry entry is the
deferred PCM SFX attempt, which is different material. The nearest graphics
families are RGB rendered frames (CoinRun), RGBA icons, PBR maps and baked
lightmaps. None of them is single-palette index art. Strict v2 collision is
measured by the gate at build time.

## Regenerating the inventory

```
git clone --filter=blob:none --no-checkout https://github.com/freedoom/freedoom.git /tmp/fd
python3 -I scripts/discover_inventory.py --repo /tmp/fd > scripts/lump_inventory_v0.13.0.tsv
```
