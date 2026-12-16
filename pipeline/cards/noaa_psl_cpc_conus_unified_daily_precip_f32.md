# NOAA CPC Unified Gauge-Based Analysis of Daily Precipitation over CONUS V1.0 Retrospective (0.25 deg, 120x300, 1997-2006): Daily Accumulated Precipitation Fields (mm), Native Float32 NetCDF4 (NOAA PSL)

- Candidate id: `noaa_psl_cpc_conus_unified_daily_precip_f32`
- Width: float32
- Quantity: Daily accumulated precipitation (mm/day) from the CPC unified gauge-based optimal-interpolation analysis over CONUS, one 120x300 field per day, kept as stored: exact 0.0 for dry analysed cells, continuous positive amounts (observed 0.02 to ~100 mm), and the missing-value fill outside the analysis domain (ocean, Canada, Mexico).
- Source: https://psl.noaa.gov/data/gridded/data.unified.daily.conus.html
- Resources: https://downloads.psl.noaa.gov/Datasets/cpc_us_precip/, https://downloads.psl.noaa.gov/Datasets/cpc_us_precip/precip.V1.0.2000.nc
- License: LicenseRef-US-Government-Public-Domain
- License evidence: https://psl.noaa.gov/data/gridded/data.unified.daily.conus.html
- License quote: Dataset page USAGE & CITATION: 'If you acquire data products from PSL, we ask that you acknowledge us in your use of the data ... This will help PSL to justify keeping the data freely available online.' PSL disclaimer (precedent quoted in accepted noaa_psl_hmt_parsivel_raw_dsd_velocity_counts_u8): 'The information on government servers are in the public domain, unless specifically annotated otherwise, and may be used freely by the public...'
- Natural record: One analysis day: the 120x300 precip field (36,000 float32), stored as one HDF5 chunk per day (decompressed chunk size 144,000 bytes observed).
- Estimated samples: 3,652
- Estimated primary values: 131,472,000
- Estimated download bytes: 105,000,000
- Estimated primary bytes: 525,888,000
- Decode path: NetCDF4/HDF5 in pure stdlib (same reader family as the CESM2 pr recipe: chunk index, zlib inflate, 4-byte unshuffle). Verified on a 400 KB range of RT/precip.V1.0.2020.nc: 9 zlib streams inflate to exactly 144,000 bytes. After unshuffle, a day has 22,374 fill, ~7,000 exact zeros and ~6,500 distinct positive values (0.020..101.5 mm). Emit each day unchanged as LE float32. Use only the V1.0 retrospective folder files (1948-2006), not RT.
- Novelty kind: new_quantity
- Measurement type: gauge_precip_analysis_grid
- Instrument line: NOAA CPC Unified Gauge-Based Precipitation Analysis (optimal interpolation of ~8,000-13,000 CONUS rain gauges), V1.0 retrospective
- Archive collection: noaa_psl_gridded
- Novelty evidence: novelty.py --url https://downloads.psl.noaa.gov/Datasets/cpc_us_precip/ --terms 'cpc unified'/gauge-based/cpc_us_precip: same host only (the Parsivel u8 recipe), no registry/ledger/downstream match. Existing precipitation material: cmip6_cesm2 daily pr (model output, no exact zeros, no fill), RADOLAN i16 radar precip, and reanalysis point series (f64). No gridded gauge-analysis precipitation exists at any width. measurement_type gauge_precip_analysis_grid: 0 existing.
- Homogeneity: One product (CPC Unified CONUS V1.0 retrospective), one grid (0.25 deg, 120x300), one unit (mm/day), one fill convention, consecutive days 1997-01-01..2006-12-31 (10 yearly files). Do not mix RT-folder years (2007+, real-time version) or the global 0.5-deg product.
- Risks: (1) Fill share is high (~62% of cells, below the 80% warning). The non-fill part is zero-heavy plus continuous skewed amounts, so the regime is a masked sparse field like the siconc candidate, but with very different proportions and value distribution (heavy-tailed mm vs. mass near 100%). If both are built, the gate may still see them as close; build siconc first. (2) Interpolated analysis, not raw gauges. It is the published product. (3) The HDF5 layout of PSL files (netCDF4, likely superblock v0/v2) must be confirmed by the builder. Pin per-file size and Last-Modified/ETag (files were re-stamped 2026-10-13).
- Probe evidence: PSL directory listing (2026-12-15): precip.V1.0.1948.nc ... precip.V1.0.2006.nc (59 files, ~7.8-11 MB each; HEAD precip.V1.0.2000.nc content-length 11,236,108). RT/ holds 1948-2026 real-time-version files. The first 8 bytes of an RT file are the HDF5 signature. Header strings: 'Daily Accumulated Precipitation', 'CPC Unified Gauge-Based Analysis of Daily Precipitation over CONUS RT', missing_value. Trial decode of two daily chunks gave the zero/fill/positive split above.

Proposed by the autocollect scout on 2026-12-15 (transcript `.data/pipeline/logs/scout_32bit/scout.20261215_231702_476232.jsonl`).
