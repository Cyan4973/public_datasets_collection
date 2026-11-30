# ARPA-E PERFORM (NREL) ERCOT 2018 Day-Ahead Site-Level Probabilistic Wind-Power Forecasts: Hourly 1st-99th Percentile Matrices (BMA on 51-Member ECMWF Ensemble), Native Float64

- Candidate id: `arpae_perform_ercot_dayahead_wind_quantile_forecasts_f64`
- Width: float64
- Quantity: Forecast wind-plant power output (MW) at percentiles 1..99 for each hourly target time of 2018. Dataset 'forecasts' in each site HDF5 file is 8760 x 99 IEEE float64 (rows = forecast hours, columns = percentiles, so each row is monotone non-decreasing). Day-ahead product: 11-h lead time, 48-h horizon, hourly resolution, daily update; Bayesian Model Averaging over 51 ECMWF ensemble members.
- Source: https://registry.opendata.aws/arpa-e-perform/
- Resources: https://arpa-e-perform.s3.amazonaws.com/?list-type=2&prefix=ERCOT/2018/Wind/Forecasts/Day-ahead/Site_level/, https://arpa-e-perform.s3.amazonaws.com/ERCOT/2018/Wind/Forecasts/Day-ahead/Site_level/Site_aguayo_wind_wind_day-ahead_fcst_2018.h5, https://github.com/PERFORM-Forecasts/documentation, https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/arpa-e-perform.yaml
- License: CC BY 3.0 US
- License evidence: https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/arpa-e-perform.yaml
- License quote: License: Creative Commons Attribution 3.0 United States License (AWS Open Data Registry entry for ARPA-E PERFORM Forecast data, ManagedBy: National Renewable Energy Laboratory)
- Natural record: One wind plant's (site's) 2018 day-ahead probabilistic forecast file: the full 8760 x 99 'forecasts' matrix (866,240 values). issue_time and forecast_time are auxiliary only.
- Estimated samples: 100
- Estimated primary values: 86,624,000
- Estimated download bytes: 585,000,000
- Estimated primary bytes: 692,992,000
- Decode path: Pure-stdlib HDF5 reader. Superblock v0 with v1 object headers and a symbol-table root group (datasets 'forecasts', 'issue_time', 'forecast_time', 'meta'). The 'forecasts' layout is chunked v3, one chunk (8760,99,8) per file under a v1 B-tree type-1 node, deflate filter (id 1). Read the chunk address from the B-tree, zlib.decompress, then struct.unpack '<d'. Probe verified: chunk at 0xfb0, 5,882,631 compressed bytes inflating to 867,240 doubles, little-endian float64 (datatype class 1, size 8).
- Novelty kind: new_modality
- Measurement type: probabilistic_power_forecast
- Instrument line: NREL BMA post-processing of the ECMWF 51-member ensemble (WRF/SAM wind-plant power model)
- Archive collection: aws_open_data_arpa_e_perform
- Novelty evidence: novelty.py --url on the bucket prefix and --terms 'arpa-e perform', 'probabilistic forecast', 'ERCOT': no matches in recipes, registry, ledger or downstream. --type probabilistic_power_forecast --archive aws_open_data_arpa_e_perform: 0 and 0. No measurement type in the vocabulary covers ensemble-calibrated forecast-quantile matrices. Closest are energy_load_series(_simulated) (point load series), electricity_market_clearing_price and grid_frequency, none of them quantile forecasts of renewable generation.
- Homogeneity: Use one ISO (ERCOT), one year (2018), one resource (wind), one horizon (Day-ahead) and one level (Site_level). All files share the same BMA/ECMWF generation process, unit (MW), shape (8760x99) and dtype. Excluded: BA-level aggregates, 'Existing' variants, other horizons (Intra-day, Intra-hour M3 ML), solar, load (different deep-learning/Gaussian generator) and other ISOs. The listing has 264 site files (about 1.53 GB). Cap at about 100 by a deterministic rule (lexically sorted, every k-th, or the first 100) to stay under 1 GB primary. Site sizes vary only through plant capacity.
- Risks: (1) Full-mantissa model-output f64: several smooth processed f64 fields have gone zlsim WEAK at this width. Mitigations: each row is a sorted 99-percentile vector with exact zeros (about 9% zeros at low percentiles and low wind) and capacity clipping, a structure no current family has, and the f32-exact fraction is only 9.7%, which is essentially the zeros. (2) This is model output, not measurement. It is a published machine-facing NREL operational product, so native_numeric. (3) A 1-day-ahead filename variant appears in other ISOs, but ERCOT 2018 is uniform. (4) The US-only CC BY 3.0 port: attribution must be kept.
- Probe evidence: S3 ListObjectsV2 on ERCOT/2018/Wind/Forecasts/Day-ahead/Site_level/: 264 .h5 objects totalling 1534.6 MB, not truncated (MISO 2019: 365 files, NYISO 2019: 73 files). A 300 KB range GET of Site_aguayo_wind_wind_day-ahead_fcst_2018.h5 was parsed: dataspace (8760, 99), float class size 8, deflate filter, chunked layout. One chunk inflated to 867,240 doubles: first row ascends 58.27 to 95.84 MW, 76,230 zeros, 782,842 distinct values, f32-exact fraction 0.097. README confirms 'Probabilistic forecasts are in the form of 1-99 percentiles' and that Day-ahead uses an 11-h lead, 48-h horizon and hourly resolution.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_64bit/scout.20261130_144434_044325.jsonl`).
