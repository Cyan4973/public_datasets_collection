# DWD Climate Data Center Gridded Daily Soil Frost Penetration Depth for Germany (grids_germany/daily/frost_depth, 1 km, 2010-2026, CC BY 4.0): Native Integer Centimetre Frost Depth from the ESRI ASCII Grids (NODATA -9999 outside Germany -> 255), Every January and February Day of 2010-2026, One Complete 654x866 Daily Grid per Sample, UInt8

- Candidate id: `dwd_cdc_grids_germany_daily_frost_depth_cm_u8`
- Width: uint8
- Quantity: Modelled daily depth of soil frost penetration in integer cm, regionalised to a 1 km grid over Germany. It is 0 where the soil is unfrozen and a smooth field up to about 30 cm in cold spells.
- Source: https://opendata.dwd.de/climate_environment/CDC/grids_germany/daily/frost_depth/
- Resources: https://opendata.dwd.de/climate_environment/CDC/grids_germany/daily/frost_depth/, https://opendata.dwd.de/climate_environment/CDC/grids_germany/daily/frost_depth/grids_germany_daily_frost_depth_201002.tgz, https://opendata.dwd.de/climate_environment/CDC/grids_germany/daily/frost_depth/DESCRIPTION_gridsgermany_daily_frost_depth_en.pdf, https://opendata.dwd.de/climate_environment/CDC/Terms_of_use.txt
- License: CC-BY-4.0
- License evidence: https://opendata.dwd.de/climate_environment/CDC/Terms_of_use.txt
- License quote: The Creative Commons BY 4.0 - Licence "CC BY 4.0" apply. For detailed information see https://www.dwd.de/copyright (Status: May 2024). This is the CDC-wide terms file covering climate_environment/CDC/, including grids_germany.
- Natural record: One daily 654x866 ESRI ASCII grid (grids_germany_daily_frost_depth_YYYYMMDD.asc). Each month's daily grids are bundled in one .tgz, but each day is a separately named grid file.
- Estimated samples: 1,007
- Estimated primary values: 570,300,000
- Estimated download bytes: 60,000,000
- Estimated primary bytes: 570,300,000
- Decode path: Use curl to fetch the 34 pinned monthly .tgz files for January and February 2010-2026 (Januaries 31,221,395 B, Februaries 28,778,362 B in total). Open them with stdlib tarfile. For each .asc member, parse the 6 header lines (ncols 654, nrows 866, cellsize 1000, NODATA_value -9999) and read the integer cells in row order. Map -9999 to 255 as the documented missing code, check every other value is an integer in 0..254, and write uint8.
- Novelty kind: new_quantity
- Measurement type: soil_frost_depth_grid
- Instrument line: dwd_agrometeorological_soil_model_regionalised_1km
- Archive collection: dwd_cdc_grids_germany_daily
- Novelty evidence: novelty.py (patched copy) with --terms 'frost depth' frost_depth AMBETI finds no recipe, registry, ledger or downstream match; the only URL overlap is the same host, from dwd_radolan_rw_precip_i16. --type soil_frost_depth_grid and --archive dwd_cdc_grids_germany both return 0. The soil types already collected (soil_moisture_grid f32, soil_temperature_insitu i16, soil_moisture_insitu) are different quantities. No frost-depth field exists at any width.
- Homogeneity: One series, one product, one grid geometry (654x866, 1 km, fixed corner coordinates) and one integer-cm unit. The archive was recomputed as a block (all tgz dated 2026-01-29). The subset rule is fixed and coherent, every January and February day, and is not chosen by frost content.
- Risks: (1) The integer-cm unit is inferred from the values and DWD convention. The builder must confirm it from the DESCRIPTION/BESCHREIBUNG PDF, which stdlib regex extraction could not read (CID fonts). (2) About 36% of every grid is NODATA outside Germany, and mild days are mostly 0, so per-grid fill warnings are possible. (3) Strict v2 neighbours could be smooth, zero-heavy u8 rasters (canopy height, fractional cover). This field is much smoother with a small integer range (H0 3.6, lzma 0.10). (4) About 570 MB primary, under the cap; January only (527 grids, about 298 MB) is a fallback under the same rule. (5) It is a modelled DWD grid product.
- Probe evidence: Listing: 203 monthly tgz files from 201001 to 202611, 163,508,428 B in total (Jan 31.2 MB, Feb 28.8 MB, Dec 20.5 MB, summer about 8 MB each). A 400 KB range GET of the 201002 tgz gave the full first member, grids_germany_daily_frost_depth_20100201.asc (3,400,046 B): ncols 654, nrows 866, cellsize 1000, NODATA -9999, 566,364 cells. 205,511 are NODATA (36%), with 29 distinct values from 0 to 27 cm (modes 13, 12, 14, 17, 18). Mapped to u8: H0 3.64 bits, zlib-9 0.122, lzma 0.103.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_8bit/scout.20261220_110814_552544.jsonl`).
