# TerraClimate (Abatzoglou, UC Merced; CC BY 4.0) Global 1/24-degree Monthly Climatic Water-Balance Model: End-of-Month Soil Water Storage (soil, mm), Native Int16 Packed Codes (scale 0.1 mm, -32768 = ocean/no-land fill). One Global 8640x4320 Monthly Field per Sample, 1950-2025

- Candidate id: `terraclimate_monthly_soil_water_storage_decimm_i16`
- Width: int16
- Quantity: Modelled end-of-month soil water storage in tenths of a millimetre, the native stored int16 code (value = code x 0.1 mm). Bounded above by the plant-extractable water-capacity map: heavy mass near 0 in arid regions, plateaus at capacity in wet regions.
- Source: https://www.climatologylab.org/terraclimate.html
- Resources: http://thredds.northwestknowledge.net:8080/thredds/fileServer/TERRACLIMATE_ALL/data/TerraClimate_soil_2020.nc, http://thredds.northwestknowledge.net:8080/thredds/dodsC/TERRACLIMATE_ALL/data/TerraClimate_soil_2020.nc.das, http://thredds.northwestknowledge.net:8080/thredds/fileServer/TERRACLIMATE_ALL/data/TerraClimate_soil_1950.nc, http://thredds.northwestknowledge.net:8080/thredds/fileServer/TERRACLIMATE_ALL/data/TerraClimate_soil_2025.nc
- License: CC BY 4.0, stated in each file's global license attribute (dataset DOI 10.5281/zenodo.23961197)
- License evidence: http://thredds.northwestknowledge.net:8080/thredds/dodsC/TERRACLIMATE_ALL/data/TerraClimate_swe_2020.nc.das
- License quote: String license "CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/)"
- Natural record: One complete global monthly field of the soil variable: time slice m of one TerraClimate_soil_YYYY.nc year file, 4320 lat x 8640 lon = 37,324,800 int16 codes in native order, ocean fill kept as -32768.
- Estimated samples: 8
- Estimated primary values: 298,598,400
- Estimated download bytes: 645,000,000
- Estimated primary bytes: 597,196,800
- Decode path: curl -C - the pinned yearly files (76-83 MB; Content-Length checked for 1950, 1958, 1985, 2020 and 2025) from the THREDDS fileServer. NetCDF4/HDF5 with superblock v2 and v2 object headers. soil is an int16 (12, 4320, 8640) dataset with chunks 12x128x128 and deflate (maybe shuffle). Decode with a pure-stdlib HDF5 walker plus B-tree-v1 chunk reader (same pattern as h5lite.py in datasets/mpc_sentinel3_olci_lfr_lqsf_flag_word_u32/scripts and the itslive/noaa_crw HDF5 readers): inflate each chunk, take plane m, place it, clip edge chunks. Emit the int16 codes unchanged. Suggested selection: 8 fields from 8 years spread 1950-2025, months rotated for seasonal diversity. The server refuses NCSS netCDF3 for grids, so whole-file download is the path.
- Novelty kind: new_source
- Measurement type: soil_moisture_grid
- Instrument line: terraclimate_climatic_water_balance_model (CHELSA v2.1 normals + ERA5 anomalies, bucket model)
- Archive collection: thredds.northwestknowledge.net/TERRACLIMATE_ALL
- Novelty evidence: novelty.py --url http://www.northwestknowledge.net/TerraClimate-Data --terms terraclimate: no matches in recipes, registry, ledger, downstream or downstream registry. --archive thredds.northwestknowledge.net: 0. measurement_type soil_moisture_grid exists only as esacci_sm_combined_daily_soil_moisture_f32 (32-bit) and the in-pipeline fao_wapor3_l1_dekadal_relative_soil_moisture_permille_i16 (relative 0..1000). No accepted 16-bit soil-moisture grid. This card is absolute storage in 0.1 mm from a climatic water-balance model.
- Homogeneity: One model, one variable, one grid, one packing (int16, scale 0.1, fill -32768), one record type (monthly global field). Only soil is emitted; the other int16 variables (aet, def, PDSI, tmax) are separate regimes and are not bundled. swe and q are int32 in this release.
- Risks: (1) Strict v2: a smooth global land grid with large ocean fill runs might sit near OISST i16, SNODAS i16 or the in-pipeline WaPOR RSM i16. Its distinctive statistics (most land mass at codes 2-6, deltas of 0 and +-10 dominant, zlib 2.45 on a land window) argue against a clone, but this is unproven. (2) If WaPOR is accepted first, a judge may call this new_content_same_modality. (3) Large natural records (74.6 MB each) with an extraction ratio of about 1/12 per yearly file; take 6 fields if the byte cap is tight. (4) The release was regenerated 2026-11-14; pin sizes and checksums. (5) I overran the probe guidance once (55 MB of OPeNDAP ASCII).
- Probe evidence: DAS: soil Int16, _FillValue -32768, scale_factor 0.1, _ChunkSizes 12,128,128; license CC BY 4.0. fileServer HEAD 200, Content-Length 82,107,032 (2020); a one-byte range GET returned 206. The first 64 KB shows an HDF5 superblock v2 with OHDR/BTHD/FRHP. July 2020 window over Colorado (256x512): 1170 distinct, top codes 3, 4, 5, 6, 2; zlib 2.45, lzma 3.21. Two full-width 512-row bands (8,847,360 values): fill 48.6%, 3574 distinct; zlib 4.43, lzma 6.42; deltas dominated by 0, +-1 and +-10. PDSI, aet, def and tmax are int16; swe and q are int32.

Proposed by the autocollect scout on 2026-12-22 (transcript `.data/pipeline/logs/scout_16bit/scout.20261222_080217_167995.jsonl`).
