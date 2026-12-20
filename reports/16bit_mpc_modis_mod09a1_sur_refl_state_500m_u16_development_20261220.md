# MODIS MOD09A1 sur_refl_state_500m uint16: development report

## Outcome

Accepted `mpc_modis_mod09a1_sur_refl_state_500m_u16`: native uint16 per-pixel surface-reflectance state QA words from Terra MODIS MOD09A1 Collection 6.1, the 8-day 500 m composite.

This is not the same material as the accepted MPC MODIS recipes (`mpc_modis_mod13a1_ndvi_i16`, `mpc_modis_mod11a2_lst_day_u16`, `mpc_modis_mod16a3gf_annual_et_u16`, `mpc_modis_mod21a2_tes_emissivity_u8`, `mpc_modis_mod10a2_eight_day_snow_chronology_u8`):
- Those recipes hold continuous geophysical quantities, or an 8-bit day-chronology byte, from other products and granules.
- This recipe holds a packed 16-bit categorical state word. Bit fields of different widths share one integer: cloud state (2 bits), shadow, land/water class (3), aerosol (2), cirrus (2), internal cloud, fire, MOD35 snow, cloud adjacency, salt pan and internal snow.

User priorities for 16 bits explicitly ask for mask/quality/flag/status regimes. Strict v2 measured STRONG: the nearest family is `tr_ood:cpk_2021_scan_angle_i16` at fdist 0.52, and the production gap is −7.9%.

## Source and rights

- **Source:** Microsoft Planetary Computer STAC `modis-09A1-061`, container `modiseuwest/modis-061-cogs`, COG asset `sur_refl_state_500m`.
- **Pinning:** 48 exact item IDs with processing timestamps. Each file's byte size and Azure Content-MD5 are pinned in `sources.tsv`, and SHA-256 receipts are written at download time.
- **Download:** 156,456,755 B in 48 COGs of 1.5–5.0 MB.
- **Access:** an anonymous short-lived SAS token, fetched at run time, refreshed every 20 minutes, never pinned or logged.
- **License:** CC0-1.0. NASA Earthdata Data Use Guidance says: "Unless the content is marked with a use restriction or license, data provided from a NASA-led mission are licensed as Creative Commons Zero (CC0)." MOD09A1 is Terra mission data distributed by LP DAAC.
- **Embedded metadata:** the DOI 10.5067/MODIS/MOD09A1.061, and no use restriction.
- **STAC license field:** "proprietary" with no link, as on every MPC MODIS collection. The manifest discloses this.
- **Citation:** Vermote, E. (2021), MOD09A1 v061, NASA EOSDIS LP DAAC.

## Shape and conversion

- **Natural record:** one complete MOD09A1 tile-composite of `sur_refl_state_500m`, a 2400×2400 grid on the MODIS sinusoidal grid.
- **Decode:** pure-stdlib TIFF IFD0 parse, which asserts:
  - 2400², BitsPerSample 16, SampleFormat 1
  - Deflate, Predictor 1, 512² tiles
  - GDAL nodata 65535
  - three overviews, which are ignored
- **Tiles:** the 25 tiles are inflated with exact-length and end-of-stream checks, and the edge padding is cropped (2400 = 4×512 + 352).
- **Output:** row-major little-endian uint16, with no bit unpacking, remapping or resampling.
- **Selection:** made before download from a 96-candidate probe table (24 land tiles × 4 composites). A candidate is kept when PERCENTLAND ≥ 75, QAPERCENTMISSINGDATA ≤ 5, overview fill ≤ 0.05, and the modal-word share over five interior primary tiles is ≤ 0.70.
  - 48 candidates pass; 45 are excluded because one word dominates, and 3 because PERCENTLAND is too low.
  - Tiles h10v05, h29v11 and h30v11 drop out entirely, because clear-land word 72 dominates every composite.
- **Missing values:** fill 65535 is kept in place. Build and verify apply the same thresholds:
  - fill ≤ 0.10
  - out-of-range words ≤ 0.1% of a sample
  - modal word < 0.80 of a sample
  - at least 50 distinct non-fill words
  - no duplicate grids

## Accepted output

- **Samples:** 48, on 21 tiles across six continents, 2023 DOY 017/113/209/289.
- **Primary values:** 276,480,000 uint16.
- **Primary bytes:** 552,960,000, each sample 11,520,000 B (5,760,000 values).
- **Fill:** 52 pixels in 3 samples (h11v03/209: 29, h11v04/209: 11, h25v06/289: 12).
- **Out of valid range:** 0 non-fill words above 57343. The overall maximum non-fill word is 47113.
- **Modal share per sample:** 0.192–0.629, median 0.420. The modal word is 72 in 31 samples, 1033 in 6, 136 in 5, 36872 in 4, and 200 and 32777 in one each.
- **Distinct words per sample:** 89–416, median 174.
- **High-byte share:** 0.001–0.995, median 0.37.
- **Cloudy or mixed share:** 0.014–0.847.
- **Duplicates:** all 48 sample SHA-256 values are distinct.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** I re-ran it myself. It succeeded, re-decoding all 48 COGs with its separate reader and matching every sample byte for byte.
- **Bytes (7 samples, stdlib):** the decoded bit-field marginals are physically coherent:
  - h11v03 in January: internal snow 0.855.
  - h20v09 at DOY 209 (Congo burning season): high aerosol 0.553.
  - h19v08 at DOY 209 (monsoon): 42% cloudy.
  - Land class share is 0.78–0.97.
- **Tile seams:** neighbour equality at the 512-px seams matches the tile interiors within about 0.03, so tile placement and cropping are correct.
- **Near-duplicates:** same-tile cross-season pairs share 0.002–0.50 identical words. Their static land/water class agrees on 0.90–0.99 of pixels, as it should. There are no near-duplicates.
- **Selection:** applying the documented rule to `scripts/probe_candidates_2023.tsv` reproduces exactly the 48 pinned item IDs.
- **Rights:** the NASA Earthdata page returns 403 directly, so I read the CC0 sentence on its Wayback Machine copy. The embedded GDAL metadata has the DOI and zero restriction, license or copyright mentions. There are no token, sig or key strings in scripts, TSVs or the download log.
- **Novelty:**
  - `novelty.py --terms`: no registry or downstream hit. The only recipe hits are generic "surface reflectance" mentions in other products' descriptions.
  - `--type/--instrument/--archive`: 0/0/0.
  - `novelty.py --url` crashes on a malformed URL somewhere in the existing corpus (tool bug, not this recipe). A manual grep of manifests, registry and ledger for MOD09A1, MYD09A1, modis-09A1 and sur_refl found nothing.
  - Labeled `new_quantity`, because a categorical/bitfield raster modality already exists in the corpus (MOD10A2 chronobyte u8, S2 SCL u8, GAP/LANDFIRE class i16).
- **Flag material:** the QA word could be read as flag metadata (protocol rule 5). It is accepted as primary on three grounds:
  - It is the source-native machine-facing uint16 SDS, not a local proxy.
  - `pipeline/priorities.md` explicitly asks for mask/quality/flag/status regimes at 8 and 16 bits.
  - The accepted `mpc_modis_mod10a2_eight_day_snow_chronology_u8` is direct precedent for a native packed-bit MODIS layer.
