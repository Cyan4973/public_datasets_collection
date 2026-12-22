# ambientcg_procedural_ambient_occlusion_maps_u8

Baked ambient-occlusion (AO) maps at 2K for procedurally generated
(Substance-style) PBR materials from [ambientCG](https://ambientcg.com). The
source PNGs are native 8-bit grayscale. Each map is emitted as a 2048x2048
row-major `uint8` sample, one file per material. 255 means the texel is fully
unoccluded. Darker values mark grout, crevices and cavities in the material's
own relief.

- License: CC0 1.0 Universal (<https://docs.ambientcg.com/license/>): "All
  ambientCG assets are provided under the Creative Commons CC0 1.0 Universal
  License. This applies to the downloadable asset files ..."
- Realized output (2026-12-22 build): 97 samples of 4,194,304 values each,
  406,847,488 bytes. All 97 slots are filled. The aggregate payload SHA-256 is
  `ef534608ddb2219c56379bc6efa32323050a54f15b647b54924a080b2a3e6dc7`.
- Realized download: 111 AmbientOcclusion PNG members, 200,167,237 bytes of
  byte ranges. These are the 97 chosen maps plus 14 one-value-dominated maps
  that were fetched and then skipped. Only the AmbientOcclusion member of each
  zip is fetched.
- Selection log: 14 maps were skipped by the fill rule (WoodFloor011-016,
  WoodFloor019/020 and others; see `ingest_stats.json`), and 10 slot
  candidates were skipped on their pinned IHDR (palette or non-square).
- Kept maps:
  - mode share from 0.0098 to 0.79 (median 0.051);
  - 21 to 256 distinct values (median 205);
  - 35 material categories, led by Tiles (11), Bricks (8), PavingStones (7)
    and WoodFloor (6).

  8 maps have a mode share between 0.70 and 0.79, mostly value 255 on wood
  floors. They are kept because they pass the documented < 0.80 rule.

## Population and selection

- On 2026-12-22 the v2 API (`/api/v2/full_json?type=Material&sort=Alphabet&limit=1000`,
  offsets 0/1000/2000, `include=mapData,downloadData`) listed 2072 materials.
  773 of them meet all three conditions:
  - `creationMethod == "PBRProcedural"`;
  - `ambient-occlusion` appears in `maps`;
  - a 2K-PNG zip exists (Ground095C and Ground096C list no downloads, so they
    are dropped).

  The API ignores the `method` query parameter, and `creationMethodName` reads
  "Height field photogrammetry" for every asset, so the filter runs
  client-side on `creationMethod`, as in `ambientcg_photogrammetry_normalgl_u16`.
- Every AO member is STORED (method 0). 756 are 2048x2048 8-bit grayscale and
  non-interlaced. The other 17 are recorded as ineligible in
  `scripts/assets.tsv` (`ihdr_status`):
  - 12 palette PNGs: Leather016, Travertine001-004 and Travertine007-013;
  - 5 non-square maps: Bricks083 (2048x1024) and Footsteps003-006 (512x2048).
- Decoding all 756 would produce 3.17 GB, over the 1 GB cap. The 773 assets,
  in `assetId` order, are therefore split into 97 slots of 8 consecutive assets
  (the last slot has 5). Each slot contributes **its first asset whose AO map
  passes both checks**:
  - the pinned IHDR is eligible;
  - the decoded map is not dominated by one value: mode share below 0.80, and
    at least 16 distinct values.

  Flat procedural materials can be almost entirely 255 (WoodFloor011, for
  example, is 96% value 255). They are skipped in favour of the next asset in
  the same slot, so the subset stays at about 97 maps and spans the same
  categories as the population: tiles, bricks, paving stones, wood floors,
  planks, fabric, ground, concrete, road, rock, facade, roofing and others.
- `discover.sh` re-derives the table from metadata requests (API pages, 8 KiB
  zip tails, 1 KiB local-header ranges) and diffs it against the pin. It is
  optional and not part of the download contract.

## Pipeline

1. `download.sh` runs rounds of `scripts/ao.py plan`. Each round lists the
   members still needed: slot heads first, then the next candidate for any
   slot whose fetched map was dominated by one value. Each member is a range
   GET of `[local header .. end of member]` from
   `https://ambientcg.com/get?file=<id>_2K-PNG.zip`, which 302-redirects to the
   Backblaze CDN. A member is accepted only with:
   - HTTP 206;
   - a Content-Range equal to `start-end/<pinned zip size>`;
   - a local header with STORED, no data descriptor, and the expected name and
     sizes;
   - a payload CRC32 equal to the pinned central-directory CRC;
   - IHDR 2048x2048, 8-bit, colour type 0, no interlace.

   The plan step caches each screening result in a `<id>.screen.json` sidecar.
   Only `download.sh` uses these files.
2. `build.sh` re-applies the slot rule from local files without the sidecars.
   It decodes every candidate up to the chosen one with a strict pure-stdlib
   PNG decoder (chunk CRCs; no PLTE, tRNS or sBIT; contiguous IDAT; a complete
   zlib stream; exact scanline sizes; all five filters). It writes the chosen
   map's bytes unchanged, plus `ingest_stats.json` with the per-slot log of
   skipped assets and their reasons.
3. `verify.sh` independently re-resolves the selection and re-decodes every
   chosen source, comparing it byte-for-byte with the stored sample. It also:
   - recomputes statistics from the stored files and re-checks the fill rule;
   - checks uniqueness, totals, the aggregate hash and the slot log;
   - checks that the manifest `sample_count` equals the resolved count;
   - checks that the sample directory matches the index exactly.

All scripts first run a synthetic self-test: all five filter types on
random, smooth and AO-like rasters, plus rejection of CRC errors, trailing
data, RGB, 16-bit and invalid-filter inputs, the fill rule, and STORED
zip-member extraction with CRC rejection. On three real members (Asphalt021,
Tiles009, WoodFloor011) the decoder output was byte-identical to ffmpeg's
`-pix_fmt gray` output. All scripts honour `DATA_DIR` and log to
`$DATA_DIR/logs/ambientcg_procedural_ambient_occlusion_maps_u8/`.

## Deliberate exclusions

- Other maps (Color, Roughness, Metalness, NormalGL/DX, Displacement,
  Opacity). The 16-bit photogrammetry NormalGL maps are already in
  `ambientcg_photogrammetry_normalgl_u16`.
- 1K/4K/8K resolutions, to avoid resolution duplicates and keep one geometry.
- AO from PBRPhotogrammetry, PBRApproximated and PBRMultiAngle assets, which
  come from different baking pipelines.
- Palette and non-square AO members (see above).
