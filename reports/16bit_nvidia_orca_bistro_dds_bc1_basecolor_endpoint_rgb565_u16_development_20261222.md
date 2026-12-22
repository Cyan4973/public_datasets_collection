# Amazon Lumberyard Bistro BC1/DXT1 BaseColor endpoint uint16 development

## Outcome

Accepted `nvidia_orca_bistro_dds_bc1_basecolor_endpoint_rgb565_u16` after one repair cycle.

This is the corpus's first GPU block-compressed texture (BCn/S3TC) family. The recipe emits the two native RGB565 endpoint words of every BC1 block of the full-resolution mip as two aligned primary series:

- `bistro_bc1_basecolor_endpoint_color0_rgb565_u16`: block bytes 0-1, the larger endpoint.
- `bistro_bc1_basecolor_endpoint_color1_rgb565_u16`: block bytes 2-3, the smaller endpoint.

The first submission interleaved the two words, and Strict v2 flagged a lag-2 interleave (ratio 0.0). It also kept two block-level near-duplicate textures and some textures that are flat in one plane. The repair split the planes, applied the drop policy per plane and per pair, added a near-duplicate rule, and changed `novelty_kind` from `new_modality` to `new_source`.

## Source and rights

- Source: the NVIDIA ORCA Amazon Lumberyard Bistro v5.2 archive, `Bistro_v5_2.zip`.
  - 894,377,473 B, 644 entries.
  - Reached anonymously: `https://developer.nvidia.com/bistro` redirects 301, then 302 to a short-lived `__token__` URL.
- Pin: SHA-256 of the 87,721-byte central directory, `6952523951fa66eeeb4d2d39c01a8a58c38969fdf97a1a14b18cd2b29a56ee14`. It carries the CRC32 and sizes that validate every fetched member.
- License: CC BY 4.0.
  - The ORCA landing page states "Creative Commons CC-BY 4.0".
  - The archive's own `Bistro_v5_2/LICENSE.txt` is the full Attribution 4.0 International legal code. download.sh CRC-checks it and checks its title text.
  - `README.txt` gives the citation: Amazon Lumberyard, ORCA, July 2017.
- Fetch: download.sh range-fetches only the ZIP tail plus 110 exact member ranges (108 unique BC1 BaseColor textures, LICENSE.txt and README.txt), 130,749,248 B, instead of the full archive.

## Shape and conversion

- Selection:
  - Members named `Bistro_v5_2/Textures/*_BaseColor.dds` of exactly 2,796,344 B (a 2048² 12-mip DXT1 chain plus the 128-byte header): 142 members.
  - Deduplication on (CRC32, sizes) removes 34 byte-identical aliases, leaving 108.
  - Any member that is not DXT1 2048x2048 with 12 mips, or carries a DX10 header, fails the recipe.
  - The DXT5 BaseColor maps, ATI2 normal maps, Specular/Emissive maps and placeholder files are excluded.
- Conversion:
  - Inflate the member, validate the DDS header, and take bytes `128 .. 128+262144*8` (the top mip, 512x512 blocks).
  - For each 8-byte block in raster order, write the LE uint16 at bytes 0-1 to the color0 sample and the one at bytes 2-3 to the color1 sample, unchanged.
  - The 2-bit index field and the lower mips are not emitted.
- Drop policy, in member-name order; a failing texture is dropped from both series:
  - its top mip duplicates an earlier one;
  - either plane has fewer than 16 distinct words or one word over 80%;
  - one (color0, color1) pair covers over 80% of blocks;
  - near-duplicate: at least 50% same-position pair equality with an earlier kept texture (full compare only when 32 or more of the 512 block rows are identical).
- Invariant: color0 >= color1 in every kept block. Build and verify both fail if a color0 < color1 block appears.

## Accepted output

- Unique textures examined: 108
- Dropped as near-constant: 8 (Antenna_Metal, Banner_Metal, MASTER_Interior_01_Grid1, MASTER_Plastic, MASTER_Trim_Cornice, Plastic_01, Shopsign_Ties_Shop, ToffeeJar_Metal)
- Dropped as near-duplicates: 2
  - MASTER_Awning_Beams, of Awnings_Beams (pair equality 0.861)
  - Pavement_Manhole_Cover, of Pavement_Ground_Wet (0.704)
- Dropped as duplicate top mips: 0
- Samples: 98 per series, 196 in total, each 262,144 uint16 values (524,288 B)
- Values: 25,690,112 per series, 51,380,224 in total
- Bytes: 51,380,224 per series, 102,760,448 in total
- Per-sample distinct words: color0 19 / 364 / 14,321 and color1 17 / 250 / 11,944 (min / median / max)
- Top-word fill: color0 0.027-0.686 and color1 0.024-0.614
- 4-colour block fraction: 0.50-1.00. Solid (equal-endpoint) block fraction: 0.00-0.50.
- color0 < color1 blocks: 0
- Strict v2: STRONG
  - color0: best_bf 4.35 (`zl.range_pack`), transformer gap -7.39%, nearest `physionet_cves_hut_tcd_mca_velocity_i16` at fdist 0.479
  - color1: best_bf 5.07 (`zl.sparse_num`), gap -6.90%, nearest the same family at fdist 0.557
  - No redundant series, no sibling clones, no fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings. Primary output is 51,380,224 values, 102,760,448 B, 196 samples, median 262,144.
- **verify.sh:** I ran it myself. Both self-tests pass, the same 10 drops are reported with reasons, and the result is `verify=ok kept=98 dropped=10`.
  - The verifier does not import the build module.
  - It byte-compares every sample, checks index min/max, and checks the manifest counts.
- **Download path still valid:**
  - The download.sh sha256 matches the driver's recorded `download_sha`, and the file predates the download run.
  - `bistro_dds.py` changed afterwards, so I re-ran its `selftest`, `plan` and `member` subcommands offline into /tmp. The regenerated plan.json is byte-identical, and `members.sha256` checks.
- **Bytes:** I decoded six random kept members with my own stdlib code.
  - Each header is DXT1, 2048x2048, 12 mips, correct length and CRC.
  - Sample words equal block bytes 0-1 and 2-3 at fixed and 2,000 random positions.
  - color0 < color1 occurs in 0 blocks.
  - Values span 0..65535 and the R field fills all 32 bins, so the width is honest.
- **Raster order:** median equality at lag 1 (0.42) is about the same as at lag 512 (0.45), far above lag 300 (0.08).
- **Near-duplicates:** I sampled same-position equality over all 4,753 kept pairs per plane.
  - The maximum is 0.142 for color0.
  - For color1 it is 0.340, and 0.3396 of that is both blocks being black 0: coincident fill, not duplication.
- **Novelty:** terms-only `novelty.py` hits only this recipe, and a manual host/term grep over `datasets/` and the registry finds nothing. The `--url` mode crashes on a malformed URL in some other recipe (a known pipeline issue).
  - `--type/--instrument/--archive` returns 0/0/0.
  - No DDS/BCn family exists in `transformer/source_data/le-u16`.
  - `new_source` is the honest label, since codec-field and texture families already exist.
- **Rights:** I fetched the ORCA page (CC BY 4.0) and read the in-archive LICENSE.txt and README.txt. No credentials appear in any script, and the material contains no personal data.

## Residual caveats (accepted)

- All textures come from one scene and one encoder.
- A few kept textures are very compressible (Streetlight_Chains about 44x with zlib).
- The near-duplicate row screen could in principle miss scattered matches. The full pairwise scan shows none on this data.
- xz favours the interleaved stream slightly. The split follows the homogeneity rule and the OpenZL measurement.
