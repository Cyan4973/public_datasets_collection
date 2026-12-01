# ARPA-E PERFORM ERCOT day-ahead wind quantile forecast float64 development

## Outcome

Accepted `arpae_perform_ercot_dayahead_wind_quantile_forecasts_f64`. It holds NREL's ARPA-E PERFORM day-ahead probabilistic wind-power forecasts for ERCOT wind plants in 2018. Each sample is one plant's full-year matrix of hourly 1st-99th percentile forecasts, stored as native IEEE float64.

No comparable family exists in the corpus at any width. There is no renewable-generation forecast and no quantile/percentile forecast matrix, locally or downstream. The nearest energy families are of a different kind: simulated building load profiles (`nrel_resstock2021_state_enduse_load_profiles_f64`), market prices (`aemo_nem_dispatch_regional_rrp_f64`) and grid frequency. I label the novelty `new_quantity` rather than `new_modality`, because hourly simulated energy time series already exist. zlsim measured breadth OK: the nearest family is `geoschem_gc1470_fullchem_restart_species_f64` at distance 0.114, with mode share 0.099.

## Source and rights

- Source: public anonymous S3 bucket `s3://arpa-e-perform/` (us-west-2), prefix `ERCOT/2018/Wind/Forecasts/Day-ahead/Site_level/`. The listing of 2026-11-30 has 264 keys, 1,534,613,329 bytes, not truncated.
- Documentation: https://github.com/PERFORM-Forecasts/documentation. Day-ahead forecasts use ECMWF output, with Bayesian Model Averaging over the 51 ensemble members; "probabilistic forecasts are in the form of 1-99 percentiles".
- Pinned download: 53 files, 307,494,530 bytes. Each key, byte size and single-part ETag (MD5) is pinned in `sites.tsv`.
- License: CC BY 3.0 US. The AWS Open Data Registry entry `datasets/arpa-e-perform.yaml` (ManagedBy: National Renewable Energy Laboratory) states "License: Creative Commons Attribution 3.0 United States License". It lists `arn:aws:s3:::arpa-e-perform/ERCOT/` among the resources and sets no RequesterPays.
- Attribution: NREL / ARPA-E PERFORM, DOI 10.25984/1891136, recorded in the README and manifest.

## Shape and conversion

Each natural record is one site HDF5 file. The primary series is that file's `forecasts` dataset:

- shape 8760 × 99, written row-major: rows are the target hours of 2018 UTC, columns are percentiles 1..99;
- stored upstream as `<d` in one deflate chunk.

A pure-stdlib HDF5 reader walks the superblock v0, the symbol-table root group and the v1 type-1 chunk B-tree, then inflates the single chunk and writes it unchanged. The reader requires:

- dims (8760, 99);
- an IEEE little-endian float64 datatype;
- deflate as the only filter;
- one chunk at the origin, with filter mask 0;
- exactly 6,937,920 inflated bytes;
- a `forecast_time` axis equal to the 8760 consecutive hours of 2018.

`forecast_time`, `issue_time` and `meta` are not emitted.

Selection is every 5th key (indices 0, 5, ..., 260) of the code-point-sorted listing. All 264 sites would give about 1.83 GB of primary output, over the 1 GB cap. The selected sites include plants that the per-site metadata labels "Existing" and "Proposed". All of them come from the same simulation and BMA generation process, in the same unit, shape and dtype. BA-level and zone-level aggregates, the other horizons, solar, load, other ISOs and other years are excluded.

## Accepted output

- Primary samples: 53, each 867,240 values (6,937,920 bytes)
- Primary values: 45,963,720
- Primary bytes: 367,709,760
- Exact zeros: 10.39% overall; median site 8.8%, maximum 56.4% (broadview)
- f32-exact fraction: 11.56%
- NaN, Inf, negatives, and decreasing adjacent-percentile pairs: 0 in every site
- Plant capacity (sample maximum): 10.0 MW to 585.3 MW (median 200 MW). It is reached between 2,818 and 27,476 times per site through clipping; broadview is the exception at 105.
- Distinct values per site: 666,270 to 798,765 (broadview 378,077)
- Aggregate decoded SHA-256: `7cc5a68a99a26d57da8e6bc99ef372665f23b73a6d4ed6868273570341d645b9`

## Judge checks

- Gate: `gate.py` PASS, no warnings.
- Reproducibility: I ran `verify.sh` myself; it exited 0 with `samples=53 bytes=367709760 values=45963720`. `build.sh` reads only local `.data/downloads` files and runs the parser self-test. `download.latest.log` shows the current `download.sh` ran: 53 `inspect_ok` lines and `download_validation=ok`.
- Independent decode: a brute-force scan of zlib headers in the raw files of aguayo, broadview and exelon found one stream that inflates to 6,937,920 bytes (at 0xfb0). It is byte-identical to the emitted sample in each file. I decoded the small `meta` stream: the stored capacities (196.0, 82.80000305, 10.0) equal the sample maxima, which confirms MW units.
- Bit patterns: most nonzero values print with 17-18 significant digits, and about 1% have 16 zero low-mantissa bits, so there is no decimal rounding and no widening. Exponents span 2^-2 to 2^7 as expected for MW magnitudes. aguayo row 0 runs from 58.268 to 95.844 MW, matching the scout's range probe.
- Near-duplicates: the most correlated neighbouring plants reach 0.992 normalized-p50 correlation, but their value ratio has sd 0.13. Their exact equality comes only from shared zeros and caps, and zlib on a concatenated pair gains 0.0000, so none is a duplicate.
- Broadview fill check: its 4,940 rows with every percentile at zero (56% of values) form 422 scattered runs, the longest 119 h, with more in Jul-Aug. The meta records it as an Existing 82.8 MW plant in Deaf Smith County, TX. These are the source's genuine calm-hour forecasts, not a no-data block. It is one of 53 samples, and the driver reported no fill warnings.
- Rights: I opened the AWS registry YAML myself and confirmed the CC BY 3.0 US grant covers the ERCOT prefix. No credentials appear in the scripts, and there is no personal data.
- Novelty: `novelty.py` URL, terms, type, instrument and archive queries all returned no PERFORM or generation-forecast family, locally or downstream.
