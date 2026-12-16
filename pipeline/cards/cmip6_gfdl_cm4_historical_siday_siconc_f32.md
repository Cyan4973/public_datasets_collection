# CMIP6 GFDL-CM4 Historical r1i1p1f1 Daily Sea-Ice Area Fraction (SIday siconc, SIS2 0.25-deg tripolar conservatively regridded to 90x144 gr2), Native Float32 NetCDF4

- Candidate id: `cmip6_gfdl_cm4_historical_siday_siconc_f32`
- Width: float32
- Quantity: Daily-mean sea-ice area fraction siconc (%), GFDL-SIS2 sea-ice model of the coupled GFDL-CM4 historical run. One 90x144 global field per model day, kept as stored: exactly 0.0 over ice-free ocean, continuous values from 0.001 to 100 in the pack and marginal ice zone, and _FillValue 1e20 in cells with no ocean.
- Source: https://esgf-world.s3.amazonaws.com/?list-type=2&prefix=CMIP6/CMIP/NOAA-GFDL/GFDL-CM4/historical/r1i1p1f1/SIday/siconc/
- Resources: https://esgf-world.s3.amazonaws.com/CMIP6/CMIP/NOAA-GFDL/GFDL-CM4/historical/r1i1p1f1/SIday/siconc/gr2/v20180701/siconc_SIday_GFDL-CM4_historical_r1i1p1f1_gr2_19900101-20091231.nc, https://esgf-world.s3.amazonaws.com/CMIP6/CMIP/NOAA-GFDL/GFDL-CM4/historical/r1i1p1f1/SIday/siconc/gr2/v20180701/siconc_SIday_GFDL-CM4_historical_r1i1p1f1_gr2_20100101-20141231.nc, https://raw.githubusercontent.com/WCRP-CMIP/CMIP6_CVs/main/CMIP6_source_id.json
- License: CC-BY-4.0
- License evidence: https://wcrp-cmip.github.io/CMIP6_CVs/docs/CMIP6_source_id_licenses.html
- License quote: CMIP6_source_id.json, GFDL-CM4 license_info: {'id': 'CC BY 4.0', 'license': 'Creative Commons Attribution 4.0 International (CC BY 4.0; https://creativecommons.org/licenses/by/4.0/)', 'history': '2018-03-01: initially published under CC BY-SA 4.0; 2022-06-08: relaxed to CC BY 4.0'}
- Natural record: One model day: the 90x144 (lat x lon) siconc field, stored as one HDF5 chunk (1,90,144) per time step. Decompressed chunk = 51,840 bytes = 12,960 float32.
- Estimated samples: 9,131
- Estimated primary values: 118,337,760
- Estimated download bytes: 104,120,488
- Estimated primary bytes: 473,351,040
- Decode path: NetCDF4/HDF5 in pure stdlib. Reuse the HDF5 reader approach of the accepted cmip6_cesm2_historical_daily_precip_f32 (superblock, object headers, chunk B-tree, zlib inflate + 4-byte unshuffle). Verified offline on a 256 KB range of the 1850-1869 file: zlib streams at offsets 44452/56086 inflate to exactly 51,840 bytes. After unshuffle the first day has 6,775 exact zeros, 3,605 fill 1e20 values and ~2,580 fractional/ice values in 0.001..100.0. Emit each day's field unchanged as little-endian float32.
- Novelty kind: new_quantity
- Measurement type: sim_sea_ice_field
- Instrument line: GFDL-CM4 coupled climate model (GFDL-SIS2.0 sea-ice component, 0.25-deg tripolar ocean/ice), CMIP6 historical
- Archive collection: esgf_world_s3_cmip6
- Novelty evidence: novelty.py --url (SIday/siconc prefix) --terms siconc/'sea ice concentration'/sea_ice: no downstream or downstream_registry match. Only local sea-ice material: noaa_cdr_seaice_conc_nh_daily_u8 (observed passive-microwave, 8-bit) and the rejected esacci CS2 thickness (L2P along-track). The same host has only the CESM2 daily pr recipe (a different model, variable and realm). No 32-bit sea-ice concentration or other sea-ice model field anywhere. measurement_type sim_sea_ice_field: --type/--archive show 0 existing.
- Homogeneity: One model (GFDL-CM4), one member (r1i1p1f1), one variable/table (SIday siconc), one grid (gr2 90x144), one dataset version (v20180701), consecutive days. Same unit (%), same fill convention, same regridding. Suggested bounded scope: the 1990-2009 and 2010-2014 files (9,131 days, ~473 MB). Alternatively 1970-2014 (3 files, ~852 MB) if more is wanted; do not add other models or members.
- Risks: Strict v2: the field is a sparse masked regime (52% exact zeros, 28% constant 1e20 fill, ~20% continuous). That is very different from the generic 1.2x noisy f32 clusters: chunks compress ~4.5x with zlib alone. It could still approach some downstream masked ERA5-style field; none was found by term search. No single value reaches the 80% fill warning, but the share of fill + zeros is high (judge may flag it). The material is regridded (conserve_order1) rather than native tripolar, but it is the published CMIP6 data object. The HDF5 layout must be confirmed by the builder (GFDL netCDF4: chunk index type and filter pipeline). The two pinned objects must be checked by size and ETag.
- Probe evidence: S3 ListObjectsV2 (2026-12-15): 9 objects under gr2/v20180701 totalling 698,304,254 bytes, e.g. 19900101-20091231 = 83,402,421 B and 20100101-20141231 = 20,718,067 B. A 256 KB range GET of the 1850-1869 file showed the attributes 'Sea Ice Area Fraction (Ocean Grid)', 'seaIce data regridded from tripolar - nominal 0.25 deg latitude/longitude to 90,144; interpolation method: conserve_order1', missing_value/_FillValue and cell_measures areacello. Trial inflate+unshuffle of two chunks gave 12,960 float32 each with the zero/fill/fraction split above. The CMIP6_CVs JSON confirms GFDL-CM4 is CC BY 4.0.

Proposed by the autocollect scout on 2026-12-15 (transcript `.data/pipeline/logs/scout_32bit/scout.20261215_231702_476232.jsonl`).
