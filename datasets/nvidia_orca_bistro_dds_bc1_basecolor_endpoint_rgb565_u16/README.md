# Amazon Lumberyard Bistro v5.2: BC1/DXT1 BaseColor endpoint colours (RGB565, uint16)

Two aligned primary series, one sample per kept 2048x2048 BC1 (S3TC DXT1) BaseColor
DDS texture of the NVIDIA ORCA Amazon Lumberyard Bistro v5.2 scene:

- `bistro_bc1_basecolor_endpoint_color0_rgb565_u16`: the native little-endian RGB565
  `color0` word (block bytes 0-1, the larger endpoint) of each 4x4 block of the
  full-resolution mip, in block raster order;
- `bistro_bc1_basecolor_endpoint_color1_rgb565_u16`: the `color1` word (block bytes
  2-3, the smaller endpoint) of the same blocks.

Each sample has 512x512 = 262,144 uint16 values (524,288 bytes). Both series hold the
same 98 textures, with the same file stems and the same block order.

## Source and license

- Landing page: <https://developer.nvidia.com/orca/amazon-lumberyard-bistro>
  ("License: Creative Commons CC-BY 4.0").
- Download: `https://developer.nvidia.com/bistro` returns 301 to `/downloads/bistro`, then 302
  to `developer.download.nvidia.com/.../Bistro_v5_2.zip?__token__=exp=...~hmac=...`.
  The token lives about 1800 s. Access is anonymous. The archive is 894,377,473 bytes,
  `application/zip`, with 644 entries.
- The archive's own `Bistro_v5_2/LICENSE.txt` is the full CC BY 4.0 legal
  code. download.sh fetches it, checks its CRC against the central directory and
  checks the title text. `README.txt` gives the citation (Amazon Lumberyard, ORCA, 2017).

## What is fetched (download.sh)

download.sh does not fetch the full 894 MB archive. It takes exact byte ranges:

1. The last 131,072 bytes: EOCD plus the 87,721-byte central directory. The SHA-256
   of the central directory is pinned (`6952523951fa66ee...`).
2. From that directory it selects `Bistro_v5_2/Textures/*_BaseColor.dds` with
   uncompressed size 2,796,344. That size is a 2048² 12-mip DXT1 chain plus the 128-byte header.
   142 members match. 34 of them are byte-identical aliases (same CRC32 and sizes;
   e.g. `Concrete_BaseColor` = `MASTER_Concrete_BaseColor` = `MASTER_Interior_01_Plaster_BaseColor`).
   That leaves 108 unique textures.
3. For each unique member, plus LICENSE.txt and README.txt, it fetches the range
   `[local header offset, next local header offset)`. That is 110 ranges, 130,618,176 bytes.
   Each range is validated before it is kept: local-header name, DEFLATE end at the
   declared size, inflated size and CRC32, and for textures the DDS header (`DDS `,
   2048x2048, 12 mips, FourCC `DXT1`, no DX10 header, exact mip-chain length).

The token is re-resolved from the landing URL when it has less than 300 s left, and
after any failed range (an expired token answers 403). A re-run skips valid members.

## Conversion (build.sh)

For each unique member, build.sh inflates the DDS file and validates the header. It takes bytes
`128 .. 128 + 262144*8` (the top mip). For every 8-byte block it writes the LE uint16 at
block bytes 0-1 (`color0`) to the color0 sample and the one at bytes 2-3 (`color1`) to the
color1 sample, unchanged. The 2-bit index field and the lower mips are not emitted.

Drop policy. Textures are processed in member-name order. A failing texture is dropped from
BOTH series. verify.sh applies the same rules with its own code.
- **Duplicate top mip:** the top-mip payload equals that of an earlier texture.
- **Near-constant, per plane:** the color0 plane or the color1 plane has fewer than 16
  distinct words, or one word over 80% of its values.
- **Near-constant pair:** one `(color0, color1)` pair covers over 80% of blocks.
- **Near-duplicate:** at least 50% of its blocks have the same `(color0, color1)` pair as
  the same-position block of an earlier kept texture. Only texture pairs that share
  32 or more identical same-position 512-block rows are fully compared. This screen
  means a texture with 50% or more equal blocks scattered so that no 32 whole rows match
  would not be caught. Among the kept textures, the highest full-compare equality for any
  pair that shares even one identical row is 6.4% (`MASTER_Book_Covers` vs `ToffeeJar_Label`).

Per-texture statistics go to `filtered/<id>/ingest_stats.json`: per-plane distinct counts,
top fills, min/max and zlib ratios; pair statistics (distinct pairs, top pair fill,
4-colour, equal-endpoint and color0<color1 block counts); the decision and its reasons;
and, for near-duplicates, the partner and the pair-equality fraction.

## Why two de-interleaved series

`color0` and `color1` are distinct struct fields of the BC1 block, not one interleaved
quantity. In the kept data `color0 >= color1` in every block (0 blocks with
`color0 < color1`; build and verify both fail if one appears). So color0 is always the
larger endpoint and color1 the smaller one. Their distributions differ: color0 is
systematically brighter. Interleaving them gave the Strict v2 lag-2 interleave flag
(ratio 0.0). The interleaved layout also hid per-plane flatness. Six textures passed the
old combined-stream rules but fail per plane: Antenna_Metal and Shopsign_Ties_Shop (color1
fill above 0.80), Banner_Metal, MASTER_Plastic and MASTER_Interior_01_Grid1 (fewer than 16
color1 words), and Plastic_01 (12 color0 / 10 color1 words).

Compression evidence:
- **Judge's planar test (OpenZL), on planar copies of the earlier 106-texture output:**
  color0 best_bf 6.19 and color1 best_bf 5.52, against 5.36 for the interleaved series.
  No sibling clones.
- **Strict v2 on this 98-texture output:** verdict STRONG, not redundant, no sibling clones,
  no fill warnings, no interleave warnings.
  - color0: best_bf 4.35 (`zl.range_pack`), production gap −7.4%, nearest
    `physionet_cves_hut_tcd_mca_velocity_i16` at fdist 0.48.
  - color1: best_bf 5.07 (`zl.sparse_num`), gap −6.9%, nearest the same family at fdist 0.56.

  The clone threshold is fdist < 0.15. These ratios are lower than the judge's planar figures
  because the drops removed the flattest, most compressible textures, and Strict v2 samples
  12 evenly spaced files from a different set.
- **xz -6, for transparency:** on 12 evenly spaced kept textures, xz -6 still compresses the
  interleaved pair stream better than the two planes compressed separately (median 5.35x vs
  5.05x). A generic LZ codec benefits from pair contexts. The split follows the
  homogeneity rule and the OpenZL measurement, not the xz figure.

## Novelty

`novelty_kind = "new_source"`. The corpus already has codec-field families (JPEG DCT
coefficients, FLAC LPC residuals, MP3 spectral lines) and texture families (ambientCG,
Poly Haven). What is new here is the source and field: GPU block-compression (BC1)
endpoint words from a game-scene asset package. This is not a new modality.

## Homogeneity and scope

Each series has one BC1 struct field, one encoder output type (BC1/DXT1 without alpha
blocks), one texture role (BaseColor albedo), one resolution (2048², 12 mips) and one scene
package. The 98 kept textures cover cobblestone, brick, plaster, wood, fabric awnings,
signage, metals, foliage and props. Excluded: the DXT5 BaseColor maps (15, with 16-byte
blocks and forced 4-colour mode), the ATI2/BC5 normal maps, the Specular/Emissive maps and
the 496-byte placeholder DDS files.

## Realized output

98 of the 108 unique textures are kept: 98 samples per series, each 524,288 bytes. That is
51,380,224 bytes (25,690,112 values) per series and 102,760,448 bytes over 196 sample files.
This matches the judge's expected count exactly. No texture is dropped as a duplicate top
mip. Ten are dropped:

| texture (`_BaseColor`) | rule | detail |
|---|---|---|
| Antenna_Metal | near-constant | color1 top fill 0.805 |
| Banner_Metal | near-constant | color1 15 distinct |
| MASTER_Interior_01_Grid1 | near-constant | color1 14 distinct |
| MASTER_Plastic | near-constant | color1 15 distinct |
| MASTER_Trim_Cornice | near-constant | pair fill 0.823 (both planes over 0.82) |
| Plastic_01 | near-constant | color0 12 / color1 10 distinct |
| Shopsign_Ties_Shop | near-constant | color1 top fill 0.808 |
| ToffeeJar_Metal | near-constant | color0 14 / color1 9 distinct |
| MASTER_Awning_Beams | near-duplicate | of Awnings_Beams, pair equality 0.861 |
| Pavement_Manhole_Cover | near-duplicate | of Pavement_Ground_Wet, pair equality 0.704 |

Across the kept textures:

| statistic | min | median | max |
|---|---|---|---|
| color0 distinct words | 19 | 364 | 14,321 |
| color1 distinct words | 17 | 250 | 11,944 |
| color0 top fill | 0.027 | 0.167 | 0.686 |
| color1 top fill | 0.024 | 0.179 | 0.614 |
| distinct (color0,color1) pairs | 35 | 3,075 | 100,259 |
| top pair fill | 0.003 | 0.082 | 0.440 |
| 4-colour (color0 > color1) block fraction | 0.50 | 0.88 | 1.00 |
| equal-endpoint (solid) block fraction | 0.00 | 0.12 | 0.50 |
| color0 zlib -6 ratio | 1.9x | 4.1x | 44x |
| color1 zlib -6 ratio | 2.0x | 4.3x | 42x |

Some kept textures are still very compressible. `Streetlight_Chains` is about 44x/42x with
zlib, and `Paris_TrafficSign_A` is about 19x/18x. These are mostly flat fills with detailed
regions. They pass every drop rule and are kept as real encoder output. The flattest kept
planes are `MASTER_Wood_Painted_Cyan` (color0 19 / color1 17 distinct) and
`MASTER_Wood_Painted3` (color1 20 distinct). Painted-wood and concrete colour variants
(`MASTER_Wood_Painted_*`, `MASTER_Concrete_*`) are different textures, not near-duplicates
at the block level.

## Probe statistics (8 small/flat members, before download)

| texture | distinct | top fill | top pair fill | 4-colour blocks | zlib |
|---|---|---|---|---|---|
| Concrete3 | 106 | 0.17 | 0.07 | 0.999 | 3.6x |
| Paris_LiquorBottle_01_Caps | 467 | 0.34 | 0.21 | 0.53 | 13x |
| Streetlight_Chains | 329 | 0.24 | 0.40 | 0.86 | 47x |
| MASTER_Trim_Cornice (dropped) | 79 | 0.41 | 0.82 | 0.97 | 101x |

These author-phase probe figures are for the combined (interleaved) stream and were taken
before the planar split. The probe subset was biased toward small compressed members.

## Files

- `download.sh`: resolve token, fetch tail plus member ranges, validate, check license.
- `build.sh`: runs `scripts/bistro_dds.py build`, after its synthetic self-test.
- `verify.sh`: runs `scripts/verify_bistro.py`, an independent re-derivation that does not
  import the build module. It first runs its own synthetic policy self-test. Then it
  re-derives both planes, re-applies the full drop policy (per-plane, pair and
  near-duplicate), and checks that both series have identical texture sets. It
  byte-compares every sample, checks the per-series index fields and plane min/max, rejects
  constant or duplicate samples and any color0 < color1 block, and checks the per-series
  manifest `sample_count`, `total_size_bytes` and `output_path`.
- `scripts/bistro_dds.py selftest`: synthetic DDS/BC1 and ZIP-member tests. It covers
  DXT5/ATI2 rejection, truncation, CRC, color0/color1 plane extraction, duplicate top mip,
  per-plane distinct and fill drops, pair fill, and the near-duplicate rule with its row
  screen.
