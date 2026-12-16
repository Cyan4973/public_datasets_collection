# MODIS MOD16A3GF annual evapotranspiration uint16 development

## Outcome

Accepted `mpc_modis_mod16a3gf_annual_et_u16`: complete Terra MOD16A3GF
Collection 6.1 gap-filled yearly 500 m evapotranspiration grids (`ET_500m`)
for calendar year 2022, taken from the Microsoft Planetary Computer COG mirror.

This is the first evapotranspiration family in the corpus. The accepted
MODIS recipes (`mpc_modis_mod13a1_ndvi_i16`, `mpc_modis_mod15a2h_fpar_u8`,
`mpc_modis_mod10a1_ndsi_snow_cover_u8`, `mpc_modis_mod21a2_tes_emissivity_u8`,
`modis_active_fire_mask_u8`) share its grid and archive. However, they carry
vegetation, snow, emissivity or fire quantities from different products and
source files. ET is a water flux in kg/m²/yr from the Penman-Monteith MOD16
algorithm. The family is stored unsigned, with a native land-cover code block
at 65529–65535.

## Source and rights

- Source: Planetary Computer STAC collection `modis-16A3GF-061`, COGs in
  `modiseuwest.blob.core.windows.net/modis-061-cogs/MOD16A3GF/`.
- Access: an anonymous, short-lived, read-only SAS signature, fetched at run
  time. No account and no key.
- Pinned scope: 51 exact item IDs (production timestamps 2023029xxxxxx) with
  byte size and Azure `x-ms-blob-content-md5`, listed in `sources.tsv`.
  Download total: 574,132,228 bytes.
- License: CC0 1.0, from NASA Earthdata *Data Use Guidance*: "Unless the
  content is marked with a use restriction or license, data provided from a
  NASA-led mission are licensed as Creative Commons Zero (CC0)."
- Supporting evidence:
  - The CMR collection record C2565791024-LPCLOUD lists no UseConstraints and
    no AccessConstraints.
  - The STAC collection names NASA LP DAAC as producer and licensor.
  - The STAC `license` field reads `proprietary`, with no link.
- Citation DOI: 10.5067/MODIS/MOD16A3GF.061.

## Shape and conversion

- **Natural record:** one complete 2400 × 2400 MODIS sinusoidal tile of the
  2022 annual composite. Each tile is one sample.
- **Decoding:** read IFD0 of each COG (uint16, Deflate, Predictor 1,
  512 × 512 tiles) and inflate its 25 tiles with exact-length checks.
- **Cropping:** remove the TIFF edge padding (2400 = 4 × 512 + 352).
- **Output:** write the grid row-major as little-endian, with no rescaling or
  remapping. Overview IFDs are ignored.
- **Codes:** the land-cover codes are kept in place, as documented in the
  LAADS file spec. They are 65535 fill, 65534 water, 65533 barren,
  65532 snow/ice, 65531 wetland, 65530 urban and 65529 unclassified.
- **Tile selection:** made before download from the 300 × 300 overviews of
  all 287 Terra tiles. A tile is kept when `ov_ocean_est <= 0.22` and
  `ov_ge30000 <= 0.50`. That gives 51 tiles, all of them kept.
- **Caps:** build and verify enforce water + fill ≤ 0.30 and all codes ≤ 0.60
  per sample, at least 1000 distinct valid values per sample, and no
  duplicate grids.

## Accepted output

- Samples: 51 (NA 8, SA 10, Africa 10, Europe 3, Asia 18, Australia 2)
- Primary values: 293,760,000 (5,760,000 per sample)
- Primary bytes: 587,520,000
- Valid ET: 26..34,247 (2.6–3,425 mm/yr), 23,906 distinct values. Each
  sample has at least 2,673 distinct values.
- Values in 65501..65528: 0
- Code share overall: 0.1164. Breakdown: barren 0.0528, water 0.0448,
  wetland 0.0114, urban 0.0033, fill 0.0024, snow/ice 0.0017,
  unclassified 0.
- Per-sample maximums: water + fill 0.195 (h08v06), all codes 0.478 (h18v07,
  almost all 65533 barren).
- Value 1825 (182.5 mm/yr): it is the smallest valid value in 18 tiles and
  covers 0.047% of valid pixels (at most 0.70%, in h27v06). It is
  source-native.
- Aggregate SHA-256 of the samples, in index order:
  `f551071534aee110499877b80a96e73a7fcc3f64ab4a24070a1ce12f785aa265`

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** I re-ran it myself. It exited 0, and all 51 grids
  re-decoded byte-identical with the independent reader.
- **Network use:** build.sh and verify.sh make no network calls.
- **Secrets:** no SAS signature or other secret appears in any recipe file.
- **Value ranges:** I read the raw uint16 bytes myself. Per-tile medians
  match the biome:

  | tile | region | median ET |
  |---|---|---|
  | h12v09 | Amazon | 1,441 mm/yr |
  | h27v06 | S China / Indochina | 973 mm/yr |
  | h19v03 | Belarus / W Russia | 493 mm/yr |
  | h20v02 | Siberia | 370 mm/yr |
  | h29v11 | Australian desert | 104 mm/yr |

- **Tile seams:** the mean neighbour difference across the 512-pixel tile
  seams is 1.03 times the interior value (13 tiles), so tiles are placed
  correctly.
- **Overview alignment:** 8 × 8 block means of the sample correlate with the
  source's own 300 × 300 overview at 0.990 at zero shift. At an 8-pixel
  shift the correlation falls to 0.70–0.77, and at 16 pixels to 0.33. The
  overview is not a plain box average, but this confirms the crop and
  orientation.
- **Statistics:** a full pass over all 51 samples reproduces every number in
  the README's realized-output section.
- **Tile selection:** applying the rule to `scripts/probe_candidates_2022.tsv`
  gives exactly the 51 tiles in `sources.tsv`.
- **Rights:**
  - I read the CC0 sentence on the Earthdata page myself, using curl with a
    browser user agent (WebFetch got 403).
  - The LP DAAC policy URL 301-redirects to that page.
  - I fetched CMR C2565791024-LPCLOUD: UseConstraints None, platform Terra,
    LP DAAC distributor.
  - I checked the STAC providers: NASA LP DAAC is licensor.
- **Novelty:** `novelty.py` shows no MOD16 or evapotranspiration hits in
  local, registry, ledger or downstream layers, and
  `evapotranspiration_raster` has 0 members.
- **Strict v2 (driver):** verdict OK. The nearest family is
  `tr_ood:modis_mod13a1_16day_ndvi_i16` at fdist 0.329. d_bf (1.75%) and
  c_top3 (2.58%) are both inside the clone thresholds, so the two are close
  in compression behaviour; they differ on features. No redundant series,
  sibling clones, fill warnings or interleave warnings.
- **Caveats:**
  - Coastal tiles are excluded, so the set leans toward continental
    interiors. The README documents this.
  - The README names h22v04, h23v05, h24v04 and h25v05 as examples of
    high-code desert tiles. The actual maximum is h18v07 (Sahel), which it
    does not name. This is not material.
