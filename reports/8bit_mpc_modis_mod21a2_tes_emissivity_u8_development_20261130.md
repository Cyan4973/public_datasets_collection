# MODIS MOD21A2 TES land-surface emissivity uint8 development

## Outcome

Accepted `mpc_modis_mod21a2_tes_emissivity_u8`: Terra MODIS MOD21A2 Collection 6.1 8-day 1 km land-surface spectral emissivity for thermal-infrared bands 29 (8.55 µm), 31 (11.0 µm) and 32 (12.0 µm). The data are complete source-native uint8 sinusoidal tiles from the Microsoft Planetary Computer COG mirror (`modis-21A2-061`).

This is the corpus's first land-surface emissivity family at any width. MOD21 retrieves LST and the three band emissivities jointly with the ASTER-heritage Temperature/Emissivity Separation (TES) algorithm. That makes it a different product and physical quantity from the MODIS layers already accepted from the same archive (MOD15A2H FPAR, MOD10A1 NDSI snow, MOD13A1 NDVI, MOD14A2 fire mask). Novelty kind: new quantity from a known archive and grid.

## Source and rights

- Source: Planetary Computer STAC collection `modis-21A2-061`, container `modiseuwest/modis-061-cogs`, path `MOD21A2/<h>/<v>/2023<doy>/<item>_Emis_<band>.tif`.
- Pinned objects: 92 exact item IDs (with production timestamps) × 3 bands = 276 COGs, 199,616,543 bytes. Each has a pinned byte size and Azure `x-ms-blob-content-md5` in `sources.tsv`; SHA-256 receipts are written at download time.
- Access: an anonymous short-lived SAS signature from the Planetary Computer token endpoint (no account or key). It is stored mode 600 and never printed.
- License: CC0-1.0. The NASA Earthdata Data Use Guidance states that "data provided from a NASA-led mission are licensed as Creative Commons Zero (CC0)". The Earthdata catalog entry `lpcloud-mod21a2-061` states the dataset "is openly shared, without restriction, in accordance with the EOSDIS Data Use and Citation Guidance". The STAC `license: proprietary` field is the same placeholder seen in the accepted MPC MODIS recipes.
- Citation: Hulley, G., Hook, S. (2021), MOD21A2.061, NASA LP DAAC, https://doi.org/10.5067/MODIS/MOD21A2.061.
- Caveat: granules carry `REPROCESSINGPLANNED`, so pinned production timestamps may later 404. In that case download.sh fails loudly and the README documents how to re-pin. Terra acquisitions cease on 2026-12-01, but the archived 2023 granules are unaffected.

## Shape and conversion

- Natural record: one `Emis_XX` COG of one MOD21A2 item, i.e. one sinusoidal tile × one 8-day composite × one band. Each is a 1200x1200 uint8 raster of 1,440,000 values.
- Decode: parse the classic little-endian TIFF IFD0 (BitsPerSample 8, SampleFormat 1, Deflate, Predictor 1, 512x512 tiles, GDAL nodata 0). Inflate the 9 tiles with exact-length checks, crop the edge padding (1200 = 2×512 + 176) and write row-major (y, x). Overview IFDs are ignored. There is no rescale, resample or remap.
- Values: emissivity = 0.49 + 0.002 × DN, where DN 1..255 is valid and DN 0 is fill (ocean, cloud or unretrieved). The embedded HDF-EOS metadata of every file and the Earthdata catalog variable table both confirm this. Fill is kept in place and counted per sample.
- Series: one per band; bands are never mixed.
- Scope rule: from 71 screened land candidate tiles, the recipe keeps every tile whose embedded `QAPERCENTMISSINGDATA` is ≤ 30 in both DOY 105 (2023-04-15..22) and DOY 281 (2023-10-08..15). That gives 46 tiles: Africa 13, Asia 16, Oceania 3, North America 6, South America 4, Europe 1 and East Antarctica 3.

## Accepted output

| series | samples | values | bytes | valid DN range | distinct valid DN per sample |
|---|---|---|---|---|---|
| `modis_mod21a2_8day_emis29_u8` | 92 | 132,480,000 | 132,480,000 | 2–255 | 51–199 |
| `modis_mod21a2_8day_emis31_u8` | 92 | 132,480,000 | 132,480,000 | 1–255 | 32–174 |
| `modis_mod21a2_8day_emis32_u8` | 92 | 132,480,000 | 132,480,000 | 2–255 | 28–247 |

- Total: 276 samples, 397,440,000 uint8 values and bytes. Every sample is 1,440,000 values.
- Fill: 6.16% of all pixels, with a maximum of 26.6% in one sample (h22v07, DOY 105). The fill mask is identical across bands for 90/92 tile-composites. The exceptions are h11v10 at DOY 105, where band 32 has 27 extra fill cells, and h11v10 at DOY 281, where band 31 has 1 extra.
- Period change: 34.8–99.2% of pixels differ between DOY 105 and 281 per tile and band.
- Download-to-output: 199.6 MB of COGs yield 397.4 MB of decoded primary bytes. LST, QC, angle and time layers, Aqua MYD21A2 items and the HDF are never fetched.

## Judge checks

- `gate.py`: PASS with no warnings (values 397,440,000; samples 276; median 1,440,000; width 8).
- `verify.sh`: run by the judge, exit 0. The verifier re-decodes all 276 COGs with its own TIFF reader and requires byte identity. It also recomputes every index statistic, checks counts and bytes against the manifest, and applies the duplicate and period-change checks.
- build.sh: reads only `sources.tsv`, the download receipts and local rasters; no network access.
- Bytes (stdlib struct/Counter on real samples):
  - h20v06 Sahara band 29 has H0 6.85 bits and DN p1/50/99 of 110/145/243, i.e. median emissivity 0.78 (quartz reststrahlen). Bands 31/32 over the same tile have median 0.94/0.968.
  - Vegetated, steppe and ice tiles cluster at DN 236–245 (0.96–0.98).
  - The bands are not redundant copies: H(32|31) is 1.6–3.8 bits.
  - Neighbour differences across the 512/1024 tile seams match interior columns and rows, so the tile assembly is correct.
  - DN 255 occurs in fewer than 3e-8 of valid pixels; low-tail DN (<100 for band 29, <150 for bands 31/32) in fewer than 1e-4.
- Documentation corrections (no effect on the bytes):
  - The README attributes the rare implausibly low DN values to the Antarctic ice sheet. They actually occur in h11v10 (Andes), h26v06, h19v10, h22v07 and h08v06; the three Antarctic tiles have no DN below 100.
  - The builder summary's "49–92%" period change is actually 34.8–99.2%.
- Rights: I opened the Earthdata Data Use Guidance (CC0 sentence quoted above) and the MOD21A2.061 catalog page ("openly shared, without restriction"; variable table uint8, fill 0, valid range 1–255, scale 0.002, offset 0.49). No signatures or credentials appear in sources.tsv, the probe TSV or the scripts.
- Novelty:
  - `novelty.py --terms emissivity MOD21A2 MOD21 MOD11 MYD21 "temperature emissivity separation"` matches only this candidate and the word "emissivity" in the FLIR u16 camera README.
  - `--type land_surface_emissivity`, `--instrument` and `--archive` each return 0 members.
  - URL matches are only other Planetary Computer collections.
- Breadth: zlsim verdict OK.
  - Band 29's nearest family is `google_alphaearth_satellite_embeddings_i8` (distance 0.0391, loss −0.0755), so this series is individually redundant.
  - Band 31's nearest is `noaa_asos_1min_pg1_wind_speed_u8` (0.0545) and band 32's is `nasa_pds_viking2_seis_event_envelope_u8` (0.0635); both are novel.
  - Keeping one redundant series alongside novel ones is permitted, with precedent in `grail_lgrs_kbr1c_ka_band_ranging_f64` and `noaa20_cris_fsr_sdr_radiance_spectra_f32`. Band 29 stays because it is the same coherent product and the physically most distinctive band.
- Homogeneity: one product and version (Terra only), one scale/offset/fill convention, one grid and one compositing process; one series per band.
