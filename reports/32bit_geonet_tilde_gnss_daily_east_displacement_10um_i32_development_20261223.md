# GeoNet Tilde cGNSS daily east displacement int32 development

## Outcome

Accepted `geonet_tilde_gnss_daily_east_displacement_10um_i32`. It holds the daily east-component position solutions of every long-running GeoNet / Earth Sciences NZ continuous GNSS station, one complete station history per sample, stored as exact signed int32 in 10 µm units.

This is the corpus's first geodetic station-position time series at any width. The other GeoNet families measure different quantities:

- RINEX L1 C/N0 (`geonet_gnss_rinex3_gps_l1ca_snr_decidbhz_u16`)
- seismic phase picks (`geonet_benchmark_seismic_phase_pick_arrival_time_us_i64`)
- DART bottom pressure (`geonet_dart_bpr_raw_water_pressure_kpa_f64`)

The nearest concept in the vocabulary is borehole strain (`earthscope_pb_borehole_strain_counts_i32`), which uses a different instrument and a different quantity.

## Source and rights

- Source: GeoNet Tilde time-series API v4, domain `gnss`, series `displacement/nil/1d/east`. There is one CSV per station: `https://tilde.geonet.org.nz/v4/data/gnss/<STA>/displacement/-/1d/east/2000-01-01/2026-12-01` with `Accept: text/csv`.
- Dataset DOI: 10.21420/30F4-1A55, "GeoNet Aotearoa New Zealand Continuous GNSS Network - Time Series Dataset".
- Station list: `/v4/dataSummary/gnss`, 256 stations. 217 have an east recordCount of at least 1000, and 3 landslide-monitoring sites are excluded, leaving 214.
- Download: 214 CSVs, 109,217,747 bytes. Each CSV is pinned in `stations.tsv` by Content-Length, sha256 and row count.
- License: CC BY 3.0 NZ. The GeoNet disclaimer and data policy say: "GeoNet content is copyright Earth Sciences New Zealand and is licensed under a Creative Commons Attribution 3.0 New Zealand License". The policy says "All data and images are made available free of charge" and lists this exact DOI in its dataset table. The manifest carries the attribution, sponsor acknowledgement and a modification notice.

## Shape and conversion

- Natural record: one Tilde series, the complete published daily east-displacement history of one station inside the fixed window 2000-01-01..2026-12-01, in date order. Days without a solution are absent; nothing is interpolated.
- Every row must carry the series key `gnss,<STA>,displacement,nil,1d,east`, `valueUnit` m, and a strictly increasing date inside the window.
- Conversion: `v = Decimal(value) * 100000`, asserted integral and inside int32, packed `<i`. The published 7-decimal metres always end in `00`, so they sit on an exact 1e-5 m lattice.
- Not emitted: the error (1-sigma) column, qualityControl, timestamps, and the north and up components.
- Landslide sites are excluded by a deterministic `stationLocality` rule: FOX1 "Fox Glacier landslide", which moves metres per year, and NLS3/NLS4 "Nelson Landslide". `verify.sh` enforces the exclusion.
- Width: the family spans about 18 bits. 23 of 214 samples and 2.94% of values fall outside int16, including the Kaikoura-stepped CMBL and KAIK, fast-moving VAVS (Tonga), MQZG and LYTT. Values are displacements from a reference position, so int32 is not padding a constant offset.

## Accepted output

- Pinned stations: 214. Kept: 214. Dropped: 0. Empty values: 0.
- Primary samples: 214
- Primary values: 1,340,069
- Primary bytes: 5,360,276
- Minimum sample: 1,009 values (SCTY)
- Median sample: 6,646 values
- Maximum sample: 9,710 values (WGTN)
- Global range: -101,513..165,806 (10 µm units). The maximum is one published QUAR outlier, +1.658 m with a 2.54 m error.
- Aggregate decoded SHA-256 over all samples in index order: `6a033887888f829b79c487244a666abd5d04b6b53b9f87a8b3d4b395bd2a6fd1`
- Strict v2: OK. Nearest family is `local:seismic_waveform_i32` (fdist 0.338, d_bf 7.6%, c_top3 16.7%). best_bf is 3.03 with top operation `zl.delta_int`, gap_pct is -0.36, and mode share is 0.19%.

## Judge checks

- `gate.py` passed with no warnings, and I ran `verify.sh` myself successfully.
- `download.sh` predates the driver's full download, which fetched a 217-station superset. Re-running the current `download.sh` against a scratch copy of the cache, with `DATA_DIR` under /tmp, gave 214 cache hits, 0 fetches and 109,217,747 bytes, so every sha256 and row pin validates.
- A scratch `build.sh` reproduced `samples.jsonl` byte for byte, and scratch verify passed. The build path makes no network calls.
- Bytes, checked with stdlib `struct`:
  - Trends are plausible (WGTN about -2.3 cm/yr; PILK -1.6 cm/yr).
  - The Kaikoura coseismic steps show up as single deltas of about 0.85-0.87 m at CMBL and KAIK.
  - Median day-to-day |delta| is about 1 mm.
  - The last digit is uniform across 0-9, so the 10 µm lattice is genuine.
  - There are no duplicate samples, and QC and odd-timestamp counts are 0.
- First dates match the summary earliestRecord for all 214 stations, and last dates match the cutoff except MTPR, which ends at an end-of-window gap. No API response was truncated.
- License: I fetched the disclaimer and policy pages myself, and resolved DOI 10.21420/30F4-1A55 to the GNSS time-series dataset listed on the policy page.
- Novelty: `novelty.py` found no URL match and 0/0/0 for type, instrument and archive. The vocabulary has no geodetic position type, and downstream has no GNSS position family.
- Homogeneity: I re-screened the kept station localities. PILK is bedrock, not ice. UTK1-4 show cm/yr Utiku creep, which is cm-scale and documented. Volcano and Pacific sites are the same product and unit.
- Residual notes, not blocking:
  - The exclusion rule keys only on GeoNet's locality string. NLS3/NLS4 at ±4-5 cm are excluded while the Utiku boreholes at ±10-14 cm are kept.
  - The family is small by bytes, but it is the full population of the documented scope.
  - A future GeoNet reprocessing will make `download.sh` fail loudly until `discover.sh` is re-run.
