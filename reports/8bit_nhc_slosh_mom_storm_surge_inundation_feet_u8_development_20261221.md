# NOAA NHC SLOSH MOM storm-surge inundation uint8 development

## Outcome

Accepted `nhc_slosh_mom_storm_surge_inundation_feet_u8` after repair cycle 1. The repair added the Southeast Bahamas / Turks and Caicos v4 basin (bh3). The first build had wrongly excluded it as unavailable, but the zip is live.

Each sample is one NOAA National Hurricane Center (NHC) Storm Surge Unit SLOSH Maximum-of-MEOWs (MOM) inundation raster: one basin and one hurricane category, high-tide scenario. The values are the producer's native uint8 1-foot depth-bin codes. This is the first storm-surge material in the corpus. The closest family is `jrc_glofas_flood_hazard_rp100_water_depth_f32`, a different model (LISFLOOD-FP fluvial flooding), source, representation (f32 metres) and width. The novelty label is therefore `new_source`, not the `new_modality` the card claimed.

## Source and rights

- Source: https://www.nhc.noaa.gov/gis/hazardmaps/ (linked from https://www.nhc.noaa.gov/nationalsurge/).
- 9 zips, 233,448,312 bytes, all pinned in `sources.tsv`:
  - v3, Last-Modified 2022-06-24: Southern California, Guam, American Samoa.
  - v4 20250923, Last-Modified 2025-09-25: Jamaica, Little Cayman/Cayman Brac, Central Bahamas, Northwest Bahamas, Grand Cayman, Southeast Bahamas/Turks and Caicos.
- Pinning:
  - Size per zip.
  - SHA-256 for the 6 zips up to 28 MB.
  - Uncompressed size and CRC32 for all 126 used members (`members.tsv`).
- License: US Government work, public domain. The NWS disclaimer says the information "is in the public domain, unless specifically noted otherwise, and may be used without charge for any lawful purpose", with only no-endorsement and no-misrepresentation conditions.
- The NHC page adds only a preferred citation (Zachry et al. 2015, WCAS 7(2)) and an as-is / planning-use disclaimer.
- The per-raster FGDC metadata has no `accconst`, and its `useconst` is the same planning-use disclaimer.

Deliberately not fetched:
- Yucatan v3: about 760 M depth cells, which would exceed the 1 GB cap on its own.
- CONUS: US v4, 1.65 GB.
- The 2018 `_HighTide` releases (PR, USVI, Hawaii, Hispaniola): an older processing generation with no code 100 and different top bins. Hispaniola also adds a Category 0 raster.

## Shape and conversion

Natural record: one `<basin>_Category<N>_MOM_Inundation_HIGH.tif`. These are little-endian classic TIFFs: uint8, 1 band, LZW, predictor 1 (asserted), 128×128 tiles, GDAL_NODATA 255, with an ESRI RAT (`.vat.dbf`) and a GDAL histogram (`.aux.xml`).

The pure-stdlib decoder:
1. Undoes LZW and the tiling.
2. Clips edge-tile padding.
3. Walks the raster row-major.
4. Keeps codes 1..21, where code k is (k−1) to k ft above ground and 21 is more than 20 ft.

Two codes are dropped, not remapped:
- 255: nodata, more than 99% of cells.
- 100: 'Area not mapped for inundation'. It occurs only in Jamaica, 379,184 cells per raster, and its count is recorded per sample in the index.

Any other code is fatal. Build and verify require the decoded per-code counts to equal both producer sidecars exactly, and every RAT label to match the expected 1-ft text.

Each sample is therefore the inundated cells of one map in scan order. This follows the masked-valid-cells precedent of `dataforgood_hrsl_v15_population_density_f64` and `dataverse_fao_glw4_2015_livestock_heads_f32`.

Grid spacing varies by basin: about 3 m for Guam and American Samoa, 10–12 m for the others, and a projected 1 m UTM 17N grid for Grand Cayman. Each index row records `crs_model`, `pixel_size` and `upper_left_xy`.

## Accepted output

- Samples: 42 (9 basins × categories 1–5, except Southern California, which publishes only 1–2).
- Primary values and bytes: 607,941,116.
- Median sample: 2,356,323 values (verify's v[n//2] is 2,489,799).
- Smallest sample: 24,822 values (Little Cayman/Cayman Brac Cat1).
- Largest sample: 106,173,764 values (Grand Cayman Cat5).

Depth cells per basin:

| Basin | Depth cells | Share of bytes |
|---|---|---|
| Grand Cayman | 340,728,488 | 56.0% |
| Central Bahamas | 154,472,115 | 25.4% |
| Northwest Bahamas | 51,789,273 | |
| Southeast Bahamas/Turks and Caicos | 43,462,599 | |
| Jamaica | 8,483,132 | |
| Southern California | 3,984,646 | |
| Guam | 3,030,365 | |
| American Samoa | 1,819,285 | |
| Little Cayman/Cayman Brac | 171,213 | |

- Union code counts run from code 1 at 41.5 M through a peak of about 57 M at code 3, down to about 7.7 M at code 20, with 27.5 M at code 21.
- Aggregate SHA-256 of the samples in index order: `00728ccefc798117618681928ce749356db7b51a5f3bd3032067dce8fb9d05bf`.
- Strict v2: OK.
  - Best ratio 4.89 (`zl.delta_int`), gap +0.28%.
  - Nearest family: `hf_gpt_oss_20b_mxfp4_e8m0_block_scales_u8` at fdist 0.169 (d_bf 0.215).
  - Geomorpho90m geomorphons are close on compression (d_bf 0.029) but far on features (fdist 0.231).
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I re-ran `verify.sh` myself: exit 0 in 95 s, 42 samples, 5,837 tiles cross-checked with the independent bit-serial LZW decoder.
- **Independent decode:** I wrote my own decoder (big-integer bit reader, full 2D raster reconstruction, then masking). It reproduced these samples byte for byte:
  - `little_cayman_cayman_brac_cat1`: 24,822 values.
  - `jamaica_cat3`: 1,686,388 values, with the 379,184 code-100 cells correctly dropped.
  - `guam_cat5`: 889,212 values.
- **Byte statistics:**
  - Values are only 1..21, and mean codes rise monotonically with category in every basin.
  - Mode share is at most 0.512: the >20 ft bin in Central Bahamas Cat5, which is physically plausible.
  - Zero-delta fraction is 0.57–0.87 with coherent spatial runs.
  - 42 distinct SHA-256 digests.
  - Consecutive-category histogram L1 is 0.096–0.879. The builder's summary said 0.175–0.879; the verify threshold is 0.05.
- **Upsampling check:** Grand Cayman's metadata lineage mentions a 12 m TanDEM-X DEM, but the grid is 1 m. In decoded tile bands, 0/3,048 rows were identical to the row above, value changes were uniform at x mod 2/3/4/6/8/12, and runs of length 1 were the most common. The 1 m product is genuine, not replicated 12 m cells.
- **Scope:** The live directory listing has 10 non-CONUS v3/v4 zips. All are taken except Yucatan, whose exclusion for the size cap is documented. Downloads hold exactly the 9 pinned zips.
- **Rights:** I fetched `weather.gov/disclaimer` and the NHC nationalsurge page myself and read the FGDC `.tif.xml` metadata: no restriction terms anywhere. No credentials in any script, and `build.sh` and `verify.sh` make no network calls.
- **Novelty:**
  - Terms mode and breadth-key mode both return no NHC or SLOSH family.
  - `--url` mode crashes on an unrelated malformed corpus URL, so I grepped `datasets/`, `attempts/dataset_status.tsv` and `pipeline/candidates.tsv` for nhc.noaa.gov and slosh directly. Only this staging recipe matches.
- **Housekeeping:** My band-scan script imported `slosh.py`, which refreshed the gitignored `scripts/__pycache__/*.pyc` (the directory already existed from the builder's run). No tracked or recipe file was changed.
