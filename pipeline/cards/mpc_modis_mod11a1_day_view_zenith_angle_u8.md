# Terra MODIS MOD11A1 v061 Daily 1 km Land Surface Temperature/Emissivity (NASA LP DAAC; Microsoft Planetary Computer modis-11A1-061 COGs): Native UInt8 Per-Pixel View Zenith Angle of the Daytime LST Observation (Day_view_angl, stored = signed angle + 65, 0-130 = -65..+65 deg, fill 255 where there is no clear-sky retrieval). One complete 1200x1200 sinusoidal tile-day per sample, row-major as stored. About 14 arid or semi-arid land tiles (Sahara, Arabia, Iran, Thar, Gobi, Australia, Kalahari, Atacama, US Southwest) x 12 dates (the 15th of each month of 2023), Terra only, UInt8

- Candidate id: `mpc_modis_mod11a1_day_view_zenith_angle_u8`
- Width: uint8
- Quantity: Per-pixel sensor view zenith angle (degrees, offset 65) of the selected daytime MODIS swath observation behind each 1 km LST pixel. Within each orbit segment it is a near-linear cross-track ramp from -65 to +65 deg. It has sharp seams where the daily composite switches between overpasses, and values are averaged above 30 deg latitude where several clear observations qualify.
- Source: https://planetarycomputer.microsoft.com/dataset/modis-11A1-061
- Resources: https://planetarycomputer.microsoft.com/api/stac/v1/collections/modis-11A1-061/items, https://planetarycomputer.microsoft.com/api/sas/v1/token/modiseuwest/modis-061-cogs, https://modiseuwest.blob.core.windows.net/modis-061-cogs/MOD11A1/20/05/2023182/MOD11A1.A2023182.h20v05.061.2023190005626_Day_view_angl.tif
- License: CC0-1.0 (NASA Earthdata data use guidance for NASA-led mission data)
- License evidence: https://www.earthdata.nasa.gov/engage/open-data-services-software-policies/data-use-guidance
- License quote: Unless the content is marked with a use restriction or license, data provided from a NASA-led mission are licensed as Creative Commons Zero (CC0).
- Natural record: One MOD11A1 daily tile (one hXXvYY sinusoidal tile on one day), whose Day_view_angl layer is a separate single-band COG on MPC: 1200 x 1200 = 1,440,000 uint8 values.
- Estimated samples: 168
- Estimated primary values: 241,920,000
- Estimated download bytes: 12,000,000
- Estimated primary bytes: 241,920,000
- Decode path: Pure-stdlib TIFF parse. Each COG is little-endian, uint8, 1 band, compression 8 (Deflate), predictor 1, 512x512 tiles, GDAL_NODATA 255. Read only the first IFD (overview IFDs ignored), zlib-inflate each tile, crop the padding of edge tiles, and write the 1200x1200 raster row-major. Probe-verified on h35v10 and h20v05 COGs. STAC search on modis-11A1-061 uses modis:horizontal-tile / modis:vertical-tile / platform=terra / datetime. The anonymous SAS token comes from the MPC sas/v1/token endpoint. Download with curl only.
- Novelty kind: new_quantity
- Measurement type: satellite_view_geometry_raster
- Instrument line: modis_terra_land_products
- Archive collection: planetarycomputer.microsoft.com/modis
- Novelty evidence: novelty.py --terms view_time view_angl 11A1: no recipe, registry or downstream hit for MOD11A1. The only match is mpc_modis_mod11a2_lst_day_u16, which is the 8-day product's LST_Day_1km, a different product file and quantity. measurement_type satellite_view_geometry_raster has 2 members, both 16-bit and both Strict v2 STRONG (mpc_hls2_s30_view_azimuth_vaa_centideg_u16, mpc_modis_mod13q1_relative_azimuth_angle_i16). No 8-bit family of this type exists. Bitfield QA layers (QC_Day) are deliberately not proposed, per the QA_PIXEL / SR_QA_AEROSOL screen-outs.
- Homogeneity: Single product (MOD11A1 v061), single satellite (Terra), daytime layer only. The Night_view_angl / Aqua MYD11A1 siblings and Day_view_time are excluded, so there is one series with one unit (deg + 65). Arid tiles are chosen to keep the clear-sky fraction high. The cloud/no-retrieval fill 255 is kept as stored and documented, at about 50% on a humid summer tile and much lower over deserts.
- Risks: (1) A judge could call view geometry auxiliary metadata. The precedent is 2 accepted STRONG view-geometry families at 16 bits, and the angle is a physical magnitude, not a flag. (2) The field is highly compressible (xz ~62x on a 50%-fill tile), so the build must keep the native 255 fill. Tiles should be pinned by a clear-fraction rule so no sample is over 80% fill. (3) Above 30 deg latitude, averaged multi-observation angles slightly break the pure ramp structure. That is native behaviour, not a defect. (4) The STAC collection license field reads 'proprietary'. The same NASA CC0 evidence chain is accepted for 6+ MPC MODIS recipes.
- Probe evidence: 2026-12-24: STAC items for modis-11A1-061 list Day_view_angl as uint8 COG assets. The SAS token was issued anonymously. A 1-byte range GET on MOD11A1.A2023182.h20v05 Day_view_angl returned HTTP 206. The full 67 KB COG decoded with stdlib zlib to 1200x1200 values: 1,440,000 values, 50.5% fill 255, min 0, max 129, 79 distinct codes. A row sample shows ramps (36,39,42,45...) and seams. xz ratio 62x. Ocean tile h35v10: 22 KB, almost all fill (so ocean tiles are excluded).

Proposed by the autocollect scout on 2026-12-24 (transcript `.data/pipeline/logs/scout_8bit/scout.20261224_225907_479963.jsonl`).
