# MODIS MOD17A2HGF 8-day GPP int16 development

## Outcome

Accepted `mpc_modis_mod17a2hgf_gpp_8day_i16`. The recipe collects complete Terra MOD17A2HGF Collection 6.1 gap-filled 8-day 500 m gross primary productivity tiles (`Gpp_500m`) from the Microsoft Planetary Computer COG mirror.

This is the first gross-primary-productivity (carbon-flux) family in the corpus at any width. It shares the MODIS sinusoidal tile system and the habit of putting codes at the top of the int16 range with the accepted MOD13A1 NDVI, MOD16A3GF ET, MOD11A2 LST and MOD09A1 State QA recipes. On the bytes, however, it is distant from all of them: Strict v2 STRONG, nearest family fdist 0.507, MOD11A2 at 0.614, and the other MODIS 16-bit families not among the ten nearest.

## Source and rights

- Product: MOD17A2HGF.061 (Running & Zhao 2021), DOI 10.5067/MODIS/MOD17A2HGF.061, Terra only. Aqua `MYD17A2HGF.` items share the STAC collection and are excluded by ID prefix.
- Mirror: `https://modiseuwest.blob.core.windows.net/modis-061-cogs/MOD17A2HGF/`. Reads use the anonymous short-lived Planetary Computer SAS token, fetched at run time and never stored in the recipe.
- Pinned objects: 62 item IDs with production timestamps, byte sizes and Azure MD5s in `sources.tsv`. Total download: 511,022,541 bytes. SHA-256 receipts are written at download time.
- License: CC0 1.0 under NASA Earthdata Data Use Guidance ("Unless the content is marked with a use restriction or license, data provided from a NASA-led mission are licensed as Creative Commons Zero (CC0)"). The CMR collection record C2565791029-LPCLOUD declares no UseConstraints and AccessConstraints "None". The accepted MODIS sibling recipes rely on the same evidence.

## Shape and conversion

- Natural record: one complete 2400x2400 tile for one 8-day composite.
- Dates: one composite per tile, fixed by hemisphere before any data were inspected. Northern tiles (v ≤ 8) use 2023 DOY 193 (Jul 12–19); southern tiles (v ≥ 9) use DOY 017 (Jan 17–24).
- Tile selection: fixed before download, from 300x300 overview estimates of all 290 Terra tiles. A tile is kept when its estimated code share is ≤ 0.40 and its median valid overview value is ≥ 50. Exactly 62 tiles pass, and all are kept.
- Conversion: the primary IFD of each little-endian TIFF (int16 SampleFormat 2, Deflate, predictor 1, 512x512 tiles, nodata 32767) is inflated, the edge padding is cropped, and the grid is written row-major little-endian. There is no rescaling or remapping, and the documented codes 32761–32767 stay in place. Any other value outside 0..30000 is fatal.
- Per-sample guards, identical in build and verify:
  - water+fill share ≤ 0.40. This cap was first set at 0.35 and aligned with the 0.40 selection rule after h29v12 realized 0.352; no tile was added or dropped.
  - total code share ≤ 0.50
  - at least 300 distinct valid values
  - no single value at 80% or more
  - no duplicate grids

## Accepted output

- Primary samples: 62 (40 at DOY 193, 22 at DOY 017). Continents: North America 11, South America 12, Europe 6, Africa 10, Asia 18, Australia 5.
- Primary values: 357,120,000
- Primary bytes: 714,240,000, i.e. 11,520,000 per sample.
- Valid GPP per sample: minimum 0–28 and maximum 503–1391, i.e. 6–17 g C/m^2/day at the maximum.
- Distinct valid values per sample: 328–1365, median 998.5.
- Code share per sample: 0.3%–36.7%, median 8.8%. Over the whole output: water (32766) 10.54%, barren (32765) 1.05%, urban (32762) 0.43%, fill (32767) 0.43%, total 12.45%.
- Largest single value per sample: 0.4%–36.6%, median 7.7%. When it is large it is always water.
- Aggregate decoded SHA-256, sample bytes in index order: `fd88c984af5025ef4ab26bfb781c20576a52f357ca29c65d955b284fb892574b`
- Strict v2: STRONG. best_bf 3.34 (top op `zl.sparse_num`), gap_pct −1.71, nearest fdist 0.5068 (`idc_ea1141_ge_pristina_dbt_raw_projection_u16`). No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate and verify:** `gate.py` passes with no warnings. I ran `verify.sh` myself and it succeeded on all 62 samples, including an independent re-decode that must be byte-identical. `build.sh` reads only local files.
- **Cap change:** the logs confirm the builder's account. The first build failed only on the 0.35 water+fill cap at h29v12, and the cap was raised to the pre-registered 0.40.
- **Tile selection:** replaying the rule on `scripts/probe_candidates_2023.tsv` (290 tiles, all structurally valid) gives exactly the 62 tiles in `sources.tsv`.
- **Bytes:** I read 7 samples with `array('h')`. Neighbor differences across TIFF tile seams match those elsewhere. Against each file's own 1200-pixel overview, clean 2x2 blocks agree within a median of 3–6 and a maximum of about 115, also in the cropped edge region; the only large outliers sit next to code pixels, where GDAL's average mixes codes in. So tile placement and cropping are correct.
- **Rights:** I read the CC0 sentence in the Wayback copy of the Earthdata page (the live page returns 403) and fetched the CMR record myself. No SAS token appears anywhere in the recipe.
- **Novelty:** `novelty.py --url` crashes on a malformed URL in another recipe (a tool bug), so I grepped manifests for `modis-061-cogs`: 9 accepted MODIS recipes use it, none of them MOD17. The term, type and vocabulary queries find no GPP or productivity family locally, in the registry or downstream.
- **Cosmetic:** the README's per-continent split ("North America 13, Europe and Africa 14+") is slightly off; the realized split is listed above. The scope claims themselves (62 tiles, six continents) are realized.
