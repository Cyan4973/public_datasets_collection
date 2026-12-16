# ACTRIS Cloudnet Jülich (JOYCE) Daily Classification Product: Radar+Lidar Atmospheric Target Classification (CloudnetPy target_classification, codes 0-10: clear, droplets, drizzle/rain, ice, supercooled, melting, aerosol, insects) on the 30-s x Range-Gate Time-Height Grid, Calendar 2021, UInt8

- Candidate id: `cloudnet_juelich_target_classification_u8`
- Width: uint8
- Quantity: Per time-height pixel atmospheric target class (categorical code 0-10) from the Cloudnet synergy algorithm combining MIRA-35 cloud radar, CHM15k ceilometer, microwave-radiometer LWP and NWP model temperature; codes are the documented CloudnetPy Target enum (0 clear sky, 1 droplets, 2 drizzle/rain, 3 drizzle/rain+droplets, 4 ice, 5 ice+supercooled, 6 melting, 7 melting+droplets, 8 aerosol, 9 insects, 10 insects+aerosol)
- Source: https://cloudnet.fmi.fi/api/files?product=classification&site=juelich&dateFrom=2021-01-01&dateTo=2021-12-31
- Resources: https://cloudnet.fmi.fi/api/files?product=classification&site=juelich&dateFrom=2021-01-01&dateTo=2021-12-31, https://cloudnet.fmi.fi/api/download/product/<uuid>/2021MMDD_juelich_classification.nc, https://cloudnet.fmi.fi/api/products/variables, https://raw.githubusercontent.com/actris-cloudnet/cloudnetpy/main/cloudnetpy/products/classification.py
- License: CC BY 4.0
- License evidence: https://docs.cloudnet.fmi.fi/
- License quote: Cloudnet data is licensed under a Creative Commons Attribution 4.0 international licence. (Same quote is already relied on by the accepted cloudnet_lindenberg_chm15k_beta_raw_f32 and cloudnet_lindenberg_ld40_spf_backscatter_u16 recipes.)
- Natural record: One site-day classification file (YYYYMMDD_juelich_classification.nc): the 2-D target_classification array (time ~2880 profiles at 30 s x height ~500 range gates), row-major time x height
- Estimated samples: 363
- Estimated primary values: 520,000,000
- Estimated download bytes: 76,000,000
- Estimated primary bytes: 520,000,000
- Decode path: curl the per-file downloadUrl from the files API (sha256 'checksum' and 'size' pinned per file; only volatile=false files). Read the netCDF4/HDF5 file with the pure-stdlib h5lite.py already used by the accepted Cloudnet CHM15k recipe (CloudnetPy writer output; chunked deflate via zlib), take variable target_classification (stored as netCDF int, values 0-10, masked fill), assert all values in 0..10 or fill, and emit as uint8 row-major time x height. Fill (if any) → documented reserved code or reject profile per a stated policy.
- Novelty kind: new_quantity
- Measurement type: cloud_radar_lidar_target_classification
- Instrument line: actris_cloudnet_synergy_mira35_chm15k_juelich
- Archive collection: cloudnet.fmi.fi
- Novelty evidence: novelty.py --url cloudnet.fmi.fi product=classification: no classification product anywhere in recipes, registry, ledger or downstream; Cloudnet only appears as raw lidar backscatter recipes (f32, u16) and a rejected RPG-94 spectra f32 / screened HATPRO card. --type cloud_radar_lidar_target_classification: 0 same-type; vocabulary has no time-height hydrometeor/target classification type (nearest are 2-D land-cover/segmentation maps and present_weather_code point series).
- Homogeneity: Single site (Jülich JOYCE), single calendar year 2021 (363 files, all volatile=false i.e. frozen), one CloudnetPy algorithm and one code table, one instrument suite (MIRA-35 + CHM15k + HATPRO). Builder should pin the processing version/instrument PIDs from file attributes and refuse files with a different height grid or instrument set mid-year.
- Risks: (1) Clear-sky code 0 is likely >=80% of values on clear days (12-15 km column mostly clear); judge will see fill warnings, justifiable from the source (clear sky is the true state) but could prompt a repair. (2) Exact height-gate count unknown without fetching a payload (file range requests return 200 full body, ~200-300 KB); value estimates assume ~500 gates. (3) Stored as netCDF int (i4/i2 container) though the lattice is 0-10; u8 is the natural code width, not a widening. (4) Very high compressibility categorical; Strict v2 could in principle match a segmentation-label family, but the layered time-height structure is unlike any 2-D map in the corpus. (5) Shares the 'classification' theme with the FMI HCLASS and MRMS PrecipFlag cards, but geometry (vertical profiles vs horizontal maps) and code tables differ. (6) h5lite scope is narrow; it decoded CloudnetPy-written files before, but a different writer version could need small extensions.
- Probe evidence: API files query (2026-12-16): juelich 2021 → 363 classification files, 76 MB total, all 363 volatile=false, errorLevel in {info,pass,warning}; sample record shows format 'HDF5 (NetCDF4)', per-file sha256 checksum, size, pid and downloadUrl. Liveness: downloadUrl answers HTTP 200 (server ignores Range; ~0.3 MB file). /api/products/variables lists classification-target_classification ('hydrometeor type classification'). CloudnetPy source confirms the 11-code Target enum and integer storage.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_8bit/scout.20261216_024845_344642.jsonl`).
