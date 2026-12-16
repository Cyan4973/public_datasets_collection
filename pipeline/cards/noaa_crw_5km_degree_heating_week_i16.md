# NOAA Coral Reef Watch Daily Global 5 km Satellite Coral-Bleaching Heat Stress v3.1: Degree Heating Week (DHW) Grids (3600x7200, CoralTemp-based), Native Int16 (0.01 degC-weeks), Quarterly Days 2021-2023

- Candidate id: `noaa_crw_5km_degree_heating_week_i16`
- Width: int16
- Quantity: Degree Heating Weeks: the 12-week accumulation of SST HotSpots >= 1 degC above the maximum monthly mean, in 0.01 degC-weeks (scale_factor 0.01, _FillValue -32768 for land/no-data).
- Source: https://www.star.nesdis.noaa.gov/pub/socd/mecb/crw/data/5km/v3.1_op/nc/v1.0/daily/dhw/
- Resources: https://www.star.nesdis.noaa.gov/pub/socd/mecb/crw/data/5km/v3.1_op/nc/v1.0/daily/dhw/2021/ct5km_dhw_v3.1_20210101.nc, https://www.star.nesdis.noaa.gov/pub/socd/mecb/crw/data/5km/v3.1_op/nc/v1.0/daily/dhw/2021/ct5km_dhw_v3.1_20210101.nc.md5, https://www.star.nesdis.noaa.gov/pub/socd/mecb/crw/data/5km/v3.1_op/nc/v1.0/daily/dhw/2023/ct5km_dhw_v3.1_20230901.nc, https://coralreefwatch.noaa.gov/
- License: NOAA Coral Reef Watch: available for use without restriction (U.S. Government data); credit to NOAA CRW requested
- License evidence: https://www.star.nesdis.noaa.gov/pub/socd/mecb/crw/data/5km/v3.1_op/nc/v1.0/daily/dhw/2023/ct5km_dhw_v3.1_20230901.nc
- License quote: (global attribute 'license' inside each data file) "The data produced by Coral Reef Watch are available for use without restriction, but Coral Reef Watch relies on the ethics and integrity of the user to ensure that the source of the data and products is appropriately cited and credited. When using these data and products, credit and courtesy should be given to NOAA Coral Reef Watch."
- Natural record: One daily global DHW file: the degree_heating_week variable (1 x 3600 x 7200 int16). Recommended primary sample: the ocean pixels in raster order with _FillValue cells dropped (static mask, 13,001,887 values), as the ITS_LIVE recipe does. The alternative is the full native grid (25,920,000 values, about 50% fill).
- Estimated samples: 12
- Estimated primary values: 156,022,644
- Estimated download bytes: 50,000,000
- Estimated primary bytes: 312,045,288
- Decode path: netCDF4/HDF5 with the same layout as the accepted itslive_landsat8_greenland_velocity_pair_vxvy_i16 recipe. Its scripts/h5lite.py and itslive_h5.py (pure stdlib) decoded it unchanged in a scratch copy: superblock v0 plus v1 object headers, the variable is LE int16 (datatype 0x10 0x08), chunked (1,900,1800) with shuffle(2)+deflate(4), and read_int16_grid() returns 3600x7200. Check attributes scale_factor 0.01, _FillValue -32768, units degree_Celsius_weeks, and the per-file .md5 sidecar. Probed 2023-09-01: fill 49.8%, ocean zeros 65.3%, 9,226 distinct values, max 17248, nonzero median 604, zlib 7.9x.
- Novelty kind: new_quantity
- Measurement type: marine_heat_stress_index
- Instrument line: NOAA CRW CoralTemp v3.1 blended satellite SST (geostationary + polar orbiters) -> HotSpot -> 12-week DHW accumulation
- Archive collection: NOAA NESDIS STAR Coral Reef Watch 5 km v3.1_op netCDF archive
- Novelty evidence: novelty.py --url .../crw/.../dhw/ --terms 'coral reef watch' 'degree heating' coraltemp bleaching: no URL, recipe, registry, ledger or downstream matches. --type marine_heat_stress_index --archive 'NOAA Coral Reef Watch': 0 and 0. The nearest local family is noaa_cdr_oisst_v21_sst_i16, a dense gap-free SST field. DHW is a different quantity: a sparse, non-negative accumulated heat-stress index that is mostly exactly zero over the ocean, with smooth positive patches.
- Homogeneity: One product (CRW v3.1 daily 5 km DHW, netCDF v1.0), one variable, unit and lattice (0.01 degC-weeks), fixed 0.05 deg grid and static land mask. Suggested set: 1st of Jan/Apr/Jul/Oct for 2021-2023 (12 days), spaced to avoid near-duplicate consecutive days (DHW is a 12-week running accumulation). Sibling CRW products (HotSpot, SSTA, BAA) are deliberately excluded. Emit one series.
- Risks: Statistically, sparse/zero-heavy positive patches might be compared with dwd_radolan precip words or other sparse i16 rasters; unverified by zlsim. Static land/fill mask repeats in every sample if the full grid is kept (about 50% one value, under the 80% fill warning); compaction to ocean pixels removes this. Samples are large (26 MB compacted, 52 MB full), so keep about 12 to stay well under 1 GB. Values above valid_max 10000 occur (2023 max 17248) and must be kept, not clipped. Derived satellite product (from CoralTemp SST), but it is the native stored int16 field of an operational NOAA product.
- Probe evidence: Directory listing for daily/ shows dhw/, hs/, ssta/, sst/, baa/, and the year range 1985..2026. HEAD Content-Length for 8 quarterly dates was 1.97-7.03 MB (200 OK). The .md5 sidecar was fetched (35057c35... ct5km_dhw_v3.1_20210101.nc). One 5.3 MB file (2023-09-01) was fetched and decoded with the repo's HDF5 helper to get dtype, filters, chunking, attributes and the global 'license' attribute.

Proposed by the autocollect scout on 2026-12-15 (transcript `.data/pipeline/logs/scout_16bit/scout.20261215_220348_644933.jsonl`).
