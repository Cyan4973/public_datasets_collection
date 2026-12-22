# ambientCG procedural ambient-occlusion maps uint8 development

## Outcome

Accepted `ambientcg_procedural_ambient_occlusion_maps_u8`. The recipe collects native 8-bit grayscale baked ambient-occlusion (AO) maps of procedurally generated ambientCG PBR materials, one complete 2048x2048 map per sample.

This family is distinct from the accepted `ambientcg_photogrammetry_normalgl_u16`:

| | NormalGL u16 | This recipe |
|---|---|---|
| Quantity | tangent-space normal vectors | hemispherical self-occlusion |
| Width | 16-bit | 8-bit |
| Creation method | PBRPhotogrammetry | PBRProcedural |
| Zip | 1K | 2K |
| Member file | NormalGL | AmbientOcclusion |

No AO family exists locally or downstream at any width.

## Source and rights

- **Source:** the ambientCG public material library.
  - Metadata comes from the v2 API (`/api/v2/full_json?type=Material&sort=Alphabet&limit=1000`, offsets 0/1000/2000).
  - Files come from the official `https://ambientcg.com/get?file=<asset>_2K-PNG.zip` links, which redirect with a 302 to the ambientCG Backblaze CDN.
- **License:** CC0 1.0 Universal. docs.ambientcg.com/license (fetched 2026-12-22 by builder and judge) says: "All ambientCG assets are provided under the Creative Commons CC0 1.0 Universal License. This applies to the downloadable asset files and the material preview renders shown for each asset on the site."
- **Access:** anonymous; no credentials. The data is material textures only, with no personal data.
- **Pinning:** `scripts/assets.tsv` lists 773 eligible assets. Each row has the zip size, the AO member's local-header offset, data offset, size and CRC32, and the IHDR. Integrity is pinned by size and CRC32 per member, not SHA-256.

## Shape and conversion

- **Population:** 773 Material assets with:
  - `creationMethod == "PBRProcedural"`, filtered client-side because the API ignores the method filter;
  - an `ambient-occlusion` map;
  - a 2K-PNG zip.
- **Eligibility:** 756 of these are 2048x2048, 8-bit, colour type 0, non-interlaced. The other 17 are ineligible on their pinned IHDR: 12 palette PNGs and 5 non-square maps.
- **Selection:** decoding all 756 would give 3.17 GB, above the 1 GB cap. The 773 assets are therefore split, in assetId order, into 97 slots of 8. Each slot contributes its first asset that has an eligible IHDR and a decoded map with mode share below 0.80 and at least 16 distinct values.
- **Download:** only the STORED AmbientOcclusion member of each zip is fetched by HTTP range. download.sh accepts a member only if all of these hold:
  - HTTP 206;
  - an exact Content-Range whose total equals the pinned zip size;
  - a valid local header: STORED, no data descriptor, expected name and sizes;
  - a CRC32 equal to the pinned central-directory value;
  - an eligible IHDR.
- **Decoding:** pure-stdlib strict PNG decode:
  - chunk CRCs checked;
  - no PLTE, tRNS or sBIT;
  - contiguous IDAT and a complete zlib stream;
  - exact scanline length;
  - all five row filters reversed.
- **Output:** the raw row-major gray plane, with no rescaling. Members on disk carry only bKGD, pHYs, tEXt, tIME, zTXt, cHRM and iCCP ancillaries; none of these alter the samples.

## Accepted output

- Samples: 97, all slots filled, none empty
- Values per sample: 4,194,304 (2048x2048)
- Primary values: 406,847,488
- Primary bytes: 406,847,488
- Download: 111 members, 200,167,237 bytes. These are the 97 chosen maps plus 14 fill-rule-skipped maps, mostly WoodFloor011-016 and Leather017-020 at 84-99% value 255.
- Skips: 14 by the fill rule and 10 slot candidates on IHDR (Travertine007-013, Leather016, Footsteps005/006)
- Mode share: 0.0098 to 0.7917 (median 0.0508); 8 maps fall between 0.70 and 0.79
- Distinct values: 21 to 256 (median 205)
- Categories: 35. The largest are Tiles 11, Bricks 8, Paving Stones 7, Wood Floor 6, Fabric 5 and Planks 5.
- Release years: 2018 to 2026
- Aggregate payload SHA-256: `ef534608ddb2219c56379bc6efa32323050a54f15b647b54924a080b2a3e6dc7`
- Strict v2: verdict OK.
  - Candidate: best_bf 2.487 (top operation zl.range_pack), gap_pct -6.01.
  - Nearest neighbour: `noaa_rstn_sagamore_hill_srs_spectra_u8:srs_band_a`, at fdist 0.138, d_bf 0.222 and c_top3 0.462, so it is not a clone.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I ran `verify.sh` myself. It passes 97/97 with the same aggregate hash in about 65 s. It re-resolves the selection from local files, re-decodes every source, compares bytes and recomputes the index statistics.
- **Build is local only:** `build.sh` calls only `ao.py build` on local paths. There is no network code in build, verify or ao.py, and no credentials in any script.
- **Independent decode:** I converted 6 chosen members with `ffmpeg -pix_fmt gray`: Tiles103, PavingStones057, Grass007, Travertine014, WoodFloor067A and Bricks113A. All are byte-identical to the stored samples.
- **Values look like AO:** means are 110-253 and maxima 227-255. Coarse previews show dark mortar lines (Bricks039) and a dark paving grid (PavingStones057).
- **No upsampling:** even and odd neighbour-equality rates match (median 0.118 vs 0.117).
- **No near-duplicates:** across 12 visually similar pairs, the identical-texel fraction is 0.01-0.23 and the MAD is 2.7-42.
- **Low-entropy outliers:** Tiles009 (an 11 KB PNG with a perfectly periodic grid) and WoodSiding007 (row-constant) are low-entropy but genuine single maps.
- **Live probes:** Tiles103 and Grass007 both report `creationMethod` PBRProcedural with an AO map, and their 2K-PNG zip sizes match the pinned table and the live Content-Range totals.
- **License:** I fetched the license page myself and confirmed the CC0 text covers the downloadable asset files.
- **Novelty:** `novelty.py --terms` found no AO family locally or downstream. The breadth-key check found no same type or instrument; the only same-archive recipe is the 16-bit photogrammetry NormalGL family. The `--url` mode crashes on a malformed URL elsewhere in the corpus (Invalid IPv6), so I grepped the ambientCG host by hand: only that one recipe matches.
- **Claims:** the category count, mode-share and distinct-value ranges, and the 773/756/17 table split all match the builder's statements.
