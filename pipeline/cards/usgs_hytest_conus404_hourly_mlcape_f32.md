# CONUS404 (NCAR/USGS 4-km WRF Long-Term Regional Hydroclimate Reanalysis over the Conterminous US, CC BY 4.0 at NCAR GDEX d559000; USGS HyTEST OSN zarr mirror): Hourly Mixed-Layer Convective Available Potential Energy (MLCAPE, J/kg), One Complete 1015x1367 Domain Field per Sampled Hour, Native Float32

- Candidate id: `usgs_hytest_conus404_hourly_mlcape_f32`
- Width: float32
- Quantity: Mixed-layer CAPE (J kg-1) diagnosed hourly by the CONUS404 WRF 4-km run (ERA5-driven, spectrally nudged), on the 1015 x 1367 Lambert-conformal grid. Exact 0.0 over stable areas (~35% of points in a May 2004 block), heavy-tailed continuous values 4e-4 .. ~4500+ J/kg elsewhere, full float32 mantissas (2.82M distinct values in 4.41M).
- Source: https://www.sciencebase.gov/catalog/item/6372cd09d34ed907bf6c6ab1
- Resources: https://usgs.osn.mghpcc.org/hytest/conus404/conus404_hourly.zarr/.zmetadata, https://usgs.osn.mghpcc.org/hytest/conus404/conus404_hourly.zarr/MLCAPE/1500.3.4, https://usgs.osn.mghpcc.org/hytest/conus404/conus404_hourly.zarr/time/0, https://gdex.ucar.edu/datasets/d559000/
- License: CC BY 4.0 (NCAR GDEX d559000 data license); USGS FGDC metadata for the same release states use constraints: None
- License evidence: https://gdex.ucar.edu/datasets/d559000/
- License quote: GDEX d559000 page: 'Data License: ... This work is licensed under a Creative Commons Attribution 4.0 International License' (license field https://creativecommons.org/licenses/by/4.0/). USGS CONUS404_v3.0_metadata.xml: '<useconst>None. Users are advised to read the dataset's metadata thoroughly...'
- Natural record: One complete hourly CONUS404 MLCAPE field (1015 x 1367 = 1,387,505 float32 values, 5,550,020 bytes) at one valid hour, row-major (south_north, west_east), assembled from the 6 x 8 spatial zarr chunks of a 144-hour time block.
- Estimated samples: 66
- Estimated primary values: 91,575,330
- Estimated download bytes: 1,110,000,000
- Estimated primary bytes: 366,301,320
- Decode path: curl the zarr v2 .zmetadata (pin dtype '<f4', chunks [144,175,175], compressor zstd level 9, filters None, fill NaN) and the 48 chunk objects MLCAPE/<t>.<y>.<x> for 3 chosen time blocks t (time units 'hours since 1979-10-01', block t covers hours 144t..144t+143; e.g. a warm-season, a transition and a cool-season block in different decades). Decompress each chunk with the zstd CLI (/usr/bin/zstd) to exactly 144*175*175*4 bytes (zarr v2 edge chunks are full-size padded), then in pure stdlib Python slice hour k from each chunk and stitch the 1015x1367 field (y edge 140 rows, x edge 142 cols). Keep e.g. every 6th hour (alternating diurnal phases) -> 22-24 fields per block. Fail on NaN (no fill expected) or wrong lengths; pin per-chunk sizes/ETags.
- Novelty kind: new_source
- Measurement type: sim_atmos_field
- Instrument line: NCAR WRF 4-km CONUS404 reanalysis (ERA5-driven)
- Archive collection: usgs.osn.mghpcc.org/hytest/conus404
- Novelty evidence: novelty.py (wrapped to bypass a malformed-URL crash) --url https://usgs.osn.mghpcc.org/hytest/conus404/ --terms conus404 wrf mlcape graupel: no URL match, no conus404/mlcape term match in datasets/staging/registry/ledger/downstream. The only CAPE family is noaa_hrrr_conus_sfc_cape_grib_codes_u16 (16-bit HRRR GRIB codes, different model, source and width). No CAPE or convective-index family exists at 32 bits; 32-bit atmospheric model fields are ERA5 pressure-level state (smooth), CMIP6 CESM2 daily precip and GFDL siconc.
- Homogeneity: One variable (MLCAPE), one model configuration (CONUS404 WRF, single 4-km domain), one unit (J/kg), one grid; samples differ only by valid hour/season. Don't mix in other CONUS404 variables. If the driver caps downloads, use 2 blocks rather than mixing variables.
- Risks: (1) Download is ~370 MB per 144-h block (measured: 418.7 MB May-2004 block, 323.9 MB Feb-2024 block via HEAD of all 48 chunks), so 3 blocks is ~1.1 GB and may exceed a per-candidate byte cap; 2 blocks (~0.75 GB, 44-48 samples) is the fallback. (2) Strict v2: zero-heavy heavy-tailed f32 might sit near jrc_edgar2025_ch4 emissions or cpc precip f32. Not measured; the probe chunk has 35% exact zeros and 1.65x zstd-9. (3) Cool-season blocks have far more zeros (possibly >80% in January), so prefer warm/transition seasons to avoid fill warnings. (4) A 144-h block is temporally clustered; spread blocks across decades. (5) OSN endpoint is a USGS HyTEST mirror; cite the GDEX CC BY 4.0 grant for the data object.
- Probe evidence: GET .zmetadata (200): MLCAPE '<f4' shape [394488,1015,1367] chunks [144,175,175] zstd-9, attrs units 'J kg-1', long_name 'Mixed-layer convective available potential energy (CAPE)'. HEAD MLCAPE/1500.3.4 -> 10,677,686 B; summed HEAD of all 48 chunks: block 1500 = 418,670,588 B, block 2700 = 323,855,026 B. Fetched one chunk (10.7 MB), zstd -d -> 17,640,000 B = 4,410,000 f32: zeros 35.0%, NaN 0, nonzero min 4.26e-4, max 4509.3, quantiles p1 0.21 / p50 50.2 / p99 2961, distinct 2,820,495. GDEX d559000 page 200 with CC BY 4.0. ScienceBase FGDC XML useconst 'None.'

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_32bit/scout.20261221_022952_624992.jsonl`).
