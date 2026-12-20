# Terra MODIS MOD11A2 v061 8-Day 1 km Daytime Land Surface Temperature (LST_Day_1km, split-window) over Agricultural Land Tiles, Native UInt16 on the 0.02 K Lattice (0 = no retrieval), One Tile-Composite per Sample

- Candidate id: `mpc_modis_mod11a2_lst_day_u16`
- Width: uint16
- Quantity: 8-day composite daytime land surface temperature (K = DN x 0.02) from the MODIS generalized split-window algorithm. DN is native uint16 (valid 7500-65535, probes 13,000-17,100, i.e. ~260-342 K), and 0 marks no clear-sky retrieval or water.
- Source: https://planetarycomputer.microsoft.com/api/stac/v1/collections/modis-11A2-061
- Resources: https://planetarycomputer.microsoft.com/api/stac/v1/search, https://modiseuwest.blob.core.windows.net/modis-061-cogs/MOD11A2/, https://planetarycomputer.microsoft.com/api/sas/v1/sign?href=<cog>
- License: NASA open data (CC0 under NASA Earthdata Data Use Guidance). The MPC collection field reads 'proprietary' with no link, the same evidence chain as the accepted mpc_modis_mod13a1_ndvi_i16 and mpc_modis_mod16a3gf_annual_et_u16.
- License evidence: https://www.earthdata.nasa.gov/engage/open-data-services-software-policies/data-use-guidance
- License quote: Unless the content is marked with a use restriction or license, data provided from a NASA-led mission are licensed as Creative Commons Zero (CC0). While there are no restrictions on the use of these data, data users are very strongly urged to cite the data used in their work products.
- Natural record: One MODIS sinusoidal tile x 8-day composite LST_Day_1km COG (1200 x 1200 = 1,440,000 values).
- Estimated samples: 96
- Estimated primary values: 138,000,000
- Estimated download bytes: 220,000,000
- Estimated primary bytes: 276,000,000
- Decode path: Use STAC POST search on collection modis-11A2-061 with query modis:horizontal-tile/vertical-tile and a datetime window; take items whose id starts with MOD11A2 (the collection also holds MYD11A2). Download asset LST_Day_1km via a URL signed by the /api/sas/v1/sign endpoint (the per-collection token gave a signature mismatch; sign works). The COG is a 1200x1200 tiled TIFF, Deflate (259=8), no predictor (317=1), uint16. Decode with the stdlib TIFF/zlib path already in datasets/mpc_modis_mod16a3gf_annual_et_u16/scripts/et_cog.py: parse_ifds, then assemble_tiles with tags 324/325. Emit native uint16 LE, keeping 0 as the documented fill.
- Novelty kind: new_quantity
- Measurement type: land_surface_temperature_raster
- Instrument line: modis_terra_land_products
- Archive collection: planetarycomputer.microsoft.com/modis
- Novelty evidence: There is no land_surface_temperature type in the vocabulary. novelty.py --terms 'land surface temperature' LST MOD11 matches only mpc_modis_mod21a2_tes_emissivity_u8 (8-bit emissivity bands, a different product, MOD21 TES, and a different quantity), with no downstream match. --type land_surface_temperature_raster gives 0 same-type families. The same archive holds MOD13A1 NDVI i16, MOD16A3GF ET u16, MOD10A1, MOD15A2H and the fire mask, all different products and quantities. MOD11A2 has not appeared in any recipe, registry row or ledger entry.
- Homogeneity: One product (MOD11A2 v061, Terra only, Day LST), one algorithm, one 0.02 K lattice, one fill code (0). Selection: land-dominant agricultural tiles (e.g. US Corn Belt h10v04/h11v04/h10v05, Pampas h12v12/h13v12, Europe h18v04/h19v04/h20v04, India h24v06/h25v06, North China h27v05, SE Australia h29v12/h31v12, Sahel h18v07) x ~6 composites spread over one year. Exclude MYD (Aqua) and Night LST so the series stays one regime.
- Risks: (1) Strict v2: a spatially smooth-noisy gridded field (zlib 1.6-2.2, delta entropy 5.7-6.9 bits on land tiles). It could fall near mpc_modis_mod13a1_ndvi_i16, noaa_cdr_oisst_v21_sst_i16 or the thermal-DN rasters (mpc_aster_l1t_tir_u16, GOES ABI C13). This is the highest gate risk of the two candidates. (2) Fill: cloud or ocean gaps write 0 (h24v06 coastal tile 74% zero), so the builder must pin tiles and dates and exclude tile-composites with >50% fill. (3) The MPC SAS sign endpoint is anonymous but required, and accepted MPC recipes already handle it.
- Probe evidence: STAC search returned MOD11A2.A2024209.{h10v05,h11v04,h17v07,h24v06,h08v05}.061 items. Signed COG GETs were 200 at 0.8-2.4 MB each, 1200x1200, compression 8, predictor 1. Decoded stats: h11v04 0% zero, 14365..16022, 1,582 distinct, delta entropy 6.66 bits, zlib 1.59. h10v05 2.9% zero, delta entropy 6.93 bits, zlib 1.59. h08v05 21.5% zero, zlib 1.71. h17v07 26% zero, zlib 2.17. h24v06 74% zero (coastal, excluded).

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_16bit/scout.20261220_025720_911929.jsonl`).
