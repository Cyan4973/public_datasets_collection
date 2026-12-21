# NOAA Coral Reef Watch Daily Global 5 km Satellite Bleaching Alert Area, Eight Categories (BAA5, CoralTemp v3.1): Native UInt8 Heat-Stress Alert Level Codes (0 No Stress, 1 Watch, 2 Warning, 3-7 Alert Levels 1-5; 251 land/ice/missing) on the 3600x7200 0.05-degree Global Grid, One Daily Grid per Sample (1st and 15th of each month, 2024 global bleaching event), UInt8

- Candidate id: `noaa_crw_5km_baa5_bleaching_alert_level_u8`
- Width: uint8
- Quantity: Daily coral-bleaching heat-stress alert level per 5 km ocean pixel: the 'bleaching_alert_area' variable, u8, valid 0-7, _FillValue 251. It is NOAA CRW's operational 8-category thermal-stress classification, computed from the HotSpot and the 12-week Degree Heating Week accumulation.
- Source: https://coralreefwatch.noaa.gov/product/5km/index.php
- Resources: https://www.star.nesdis.noaa.gov/pub/socd/mecb/crw/data/5km/v3.1_op/nc/v1.0/daily/baa5/, https://www.star.nesdis.noaa.gov/pub/socd/mecb/crw/data/5km/v3.1_op/nc/v1.0/daily/baa5/2024/, https://www.star.nesdis.noaa.gov/pub/socd/mecb/crw/data/5km/v3.1_op/nc/v1.0/daily/baa5/2024/ct5km_baa5_v3.1_20240415.nc
- License: Public domain / unrestricted use (U.S. Government, NOAA NESDIS STAR), attribution requested
- License evidence: https://coralreefwatch.noaa.gov/satellite/docs/recommendations_crw_citation.php
- License quote: File global attribute 'license': 'The data produced by Coral Reef Watch are available for use without restriction, but Coral Reef Watch relies on the ethics and integrity of the user to ensure that the source of the data and products is appropriately cited and credited.' CRW citation page: 'NOAA Coral Reef Watch (CRW) data posted on the internet are freely available to the public. All content on this website is considered to be in the public domain and may be distributed freely.'
- Natural record: One daily global BAA5 NetCDF4 file (ct5km_baa5_v3.1_YYYYMMDD.nc). The complete (1,3600,7200) bleaching_alert_area grid is one sample, north-to-south rows as stored.
- Estimated samples: 24
- Estimated primary values: 622,080,000
- Estimated download bytes: 22,000,000
- Estimated primary bytes: 622,080,000
- Decode path: Pure-stdlib HDF5 via the h5lite.py already used by the accepted noaa_crw_5km_degree_heating_week_i16 recipe (same server, same writer). The variable is u8 (1,3600,7200) with 4 chunks of (1,1800,3600) and shuffle+deflate (identity shuffle for 1-byte elements), so zlib.decompress the chunks and place them by offset. Verified on one file: 4 chunks, 25,920,000 values. Check the attributes valid_min 0, valid_max 7, _FillValue 251 and the license sentence. The .nc.md5 sidecars can pin checksums.
- Novelty kind: new_quantity
- Measurement type: coral_bleaching_alert_level
- Instrument line: NOAA CRW CoralTemp v3.1 blended satellite SST -> HotSpot + DHW -> 8-category Bleaching Alert Area (BAA5)
- Archive collection: noaa_crw_star_5km
- Novelty evidence: Nothing for BAA / bleaching alert in datasets/, attempts/ or pipeline/candidates.tsv (grep bleaching|baa5 gave 0 hits). The only CRW recipe is noaa_crw_5km_degree_heating_week_i16: 16-bit, a different file (daily/dhw/), and a continuous 0.01 degC-week quantity. novelty.py --type coral_bleaching_alert_level --archive noaa_crw_star_5km returns 0 matches. The nearest 8-bit categorical ocean/cryosphere grids (sea-ice CDR, NIC charts, IMS snow/ice) have different class semantics and spatial structure.
- Homogeneity: One product (BAA5, 8 categories), one version (v3.1 operational, CoralTemp), one fixed global 0.05-degree grid, one daily cadence. Evenly spaced dates within one regime: the 1st and 15th of each month of 2024, which spans the 4th global bleaching event, so all 8 levels occur. Do not mix in the 5-category baa/ product or the 7-day / 365-day max composites.
- Risks: (1) Derivation: BAA is a deterministic operational classification of HotSpot plus DHW, and DHW is already collected at 16 bits. It is a distinct, pinned, machine-facing NOAA product file, but a judge could call it partly redundant with the DHW family. (2) Very high compressibility (zlib about 52x on one grid). The fill code 251 covers about 48% (land and ice), under the 80% fill warning, but it could sit near other blobby categorical rasters (IMS snow/ice, EDM, GEBCO TID) under Strict v2. Probe histogram for 2024-04-15: 251:12.42M, 0:8.41M, 1:3.39M, 4:0.41M, 2:0.39M, 5:0.36M, 3:0.30M, 7:0.14M, 6:0.10M.
- Probe evidence: The listing of daily/baa5/ shows years 1985-2026. 2024/ holds 366 files of about 0.7-0.9 MB each plus .md5 sidecars. A one-byte ranged GET with -L on ct5km_baa5_v3.1_20241015.nc returned 206. I downloaded one 915 KB file (2024-04-15) and decoded it with h5lite. Links: bleaching_alert_area, crs, lat, lon, mask, time. bleaching_alert_area is u8 (1,3600,7200), shuffle+deflate, chunk (1,1800,3600,1). The comment attribute gives the levels 0-7. Title: 'NOAA Coral Reef Watch Daily Global 5km Satellite Bleaching Alert Area (Eight Categories)'.

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_8bit/scout.20261221_085646_947560.jsonl`).
