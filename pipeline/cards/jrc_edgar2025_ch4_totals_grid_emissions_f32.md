# JRC EDGAR 2025 GHG Community Database (CC BY 4.0): Global 0.1-Degree Annual Methane Emission Gridmaps, All-Sector TOTALS (Tonnes CH4 per Cell per Year), One Year per Sample (1970-2024, every other year), Native Float32 netCDF

- Candidate id: `jrc_edgar2025_ch4_totals_grid_emissions_f32`
- Width: float32
- Quantity: Annual anthropogenic methane emissions per 0.1x0.1 degree cell, in tonnes of substance per year, summed over all EDGAR sectors. Exact zeros where there are no sources.
- Source: https://edgar.jrc.ec.europa.eu/dataset_ghg2025
- Resources: https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/EDGAR/datasets/EDGAR_2025_GHG/CH4/TOTALS/emi_nc/EDGAR_2025_GHG_CH4_{YYYY}_TOTALS_emi_nc.zip, https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/EDGAR/datasets/EDGAR_2025_GHG/CH4/TOTALS/emi_nc/, https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/EDGAR/datasets/copyright.txt, https://edgar.jrc.ec.europa.eu/readme/edgar_2025_ghg_readme.txt
- License: CC BY 4.0 (European Commission reuse policy, Decision 2011/833/EU)
- License evidence: https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/EDGAR/datasets/copyright.txt
- License quote: (c) European Union, 1995-2026 ... Any copyright and/or sui generis right on the dataset is licensed under the Creative Commons Attribution 4.0 International (CC BY 4.0) licence. Reuse is allowed provided appropriate credit is given and any changes are indicated.
- Natural record: One yearly TOTALS netCDF (EDGAR_2025_GHG_CH4_<YYYY>_TOTALS_emi.nc, inside a per-year zip) is one sample: the full 'emissions' variable, float32 (1800 lat x 3600 lon) = 6,480,000 values, native order.
- Estimated samples: 28
- Estimated primary values: 181,440,000
- Estimated download bytes: 440,000,000
- Estimated primary bytes: 725,760,000
- Decode path: Pure stdlib. zipfile extracts the .nc (one member plus _readme.html). The file is netCDF4/HDF5; h5lite (e.g. datasets/cloudnet_lindenberg_chm15k_beta_raw_f32/scripts/h5lite.py) reads the root links lat (f64 1800), lon (f64 3600) and emissions (1800,3600). Datatype is IEEE float32 LE (11201f0004000000), contiguous layout (class 1), no filters, _FillValue NaN, units 'Tonnes', long_name 'TOTALS'. Read 25,920,000 bytes at the layout address and emit them as-is. Verified on the 2020 file in this probe.
- Novelty kind: new_modality
- Measurement type: gridded_emission_inventory
- Instrument line: JRC EDGAR 2025 GHG CH4 sector-proxy gridded inventory (TOTALS)
- Archive collection: jrc_opendata_edgar
- Novelty evidence: novelty.py --terms edgar matched only SEC EDGAR (financial filings), an unrelated name clash. --terms input4mips / ceds / bb4cmip / gfed found nothing. grep of manifests: jeodpp.jrc.ec.europa.eu is used only by the GHSL recipes (built volume u32, population f64), a different JRC product. No emission-inventory measurement type exists in the vocabulary (593 types), and novelty.py --type gridded_emission_inventory --archive jrc_edgar gives 0 and 0.
- Homogeneity: One substance (CH4), one sector aggregate (TOTALS), one unit (t/cell/yr), one grid and one EDGAR 2025 release in every sample; only the year changes. Use CH4 rather than CO2: IEA-EDGAR CO2 includes IEA-derived data, so its rights are less clean. Do not mix substances (scales differ by orders of magnitude) or sectors (zero fractions range from ocean-only shipping to point-like coal mines).
- Risks: (1) Adjacent years are strongly correlated because the spatial proxies change slowly, which may read as near-duplicate samples. Every other year (28 samples) eases this. A fallback axis is the 25 CH4 sector grids of a single year, at the cost of heterogeneous sparsity. (2) Strict v2: a heavy-tailed sparse non-negative f32 grid. Possible neighbours are the pipeline's dataverse_fao_glw4_2015_livestock_heads_f32 (livestock grids are an EDGAR CH4 proxy), FIRMS FRP f32 and CMIP precipitation. But the probe shows 34% exact zeros, values over 22 decades (6.8e-15 .. 8.9e6 t, p50 0.028, p99 883), zlib 1.58x and only 0.07% f16-exact, so the exponent spread is far wider than generic bell-exponent floats. (3) The JRC FTP has served the GHSL recipes reliably; the 2020 zip downloaded cleanly at 16.4 MB.
- Probe evidence: 2026-12-20: the directory listing of EDGAR_2025_GHG/CH4/TOTALS/emi_nc/ shows 55 yearly zips 1970-2024 (~15-16 MB each). HEAD on the 2020 zip: Content-Length 16,431,797, Accept-Ranges bytes. Downloaded that one zip (within the probe budget): member EDGAR_2025_GHG_CH4_2020_TOTALS_emi.nc, 25,972,785 bytes, HDF5. h5lite: emissions (1800,3600) float32 contiguous, no filters. Stats: n 6,480,000, NaN 0, zero 2,188,426 (33.8%), 2,757,990 distinct values, nonzero min 6.82e-15, p10 2.2e-4, p50 0.028, p90 56.3, p99 883, max 8,888,230; zlib 1.58x; f16-exact 0.07% of nonzero. Fetched the copyright.txt and readme units line ('ton substance / 0.1degree x 0.1degree / year').

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_32bit/scout.20261220_071327_273988.jsonl`).
