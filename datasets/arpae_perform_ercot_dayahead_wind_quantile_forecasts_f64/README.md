# ARPA-E PERFORM ERCOT 2018 day-ahead site-level wind quantile forecasts (float64)

One sample per ERCOT wind plant. Each sample is that plant's full 2018
day-ahead probabilistic power forecast: an 8760 x 99 matrix of native IEEE
float64 MW values (rows = hourly target times of 2018 UTC, columns =
percentiles 1..99), written row-major and little-endian exactly as stored.

## Source

- NREL, ARPA-E PERFORM forecast data, public S3 bucket `s3://arpa-e-perform/`
  (AWS Open Data Registry: https://registry.opendata.aws/arpa-e-perform/).
- Prefix: `ERCOT/2018/Wind/Forecasts/Day-ahead/Site_level/`, 264 files
  `Site_<plant>_wind_day-ahead_fcst_2018.h5` (1,534,613,329 bytes, listing of
  2026-11-30, not truncated).
- Documentation: https://github.com/PERFORM-Forecasts/documentation. Day-ahead
  forecasts use an 11-hour lead time, 48-hour horizon, hourly resolution and
  daily update. They come from Bayesian Model Averaging over the 51 ECMWF
  ensemble members, and "probabilistic forecasts are in the form of 1-99
  percentiles". Technical report: https://www.nlr.gov/docs/fy23osti/79498.pdf.

## License and attribution

Creative Commons Attribution 3.0 United States (CC BY 3.0 US). The AWS Open
Data Registry entry (`awslabs/open-data-registry`,
`datasets/arpa-e-perform.yaml`, ManagedBy: National Renewable Energy
Laboratory) states: "License: Creative Commons Attribution 3.0 United States
License".

Attribution: data produced by the National Renewable Energy Laboratory (NREL)
for the ARPA-E PERFORM program. Recommended citation:

> Sergi, Brian, Feng, Cong, Zhang, Flora, Hodge, Bri-Mathias, Ring-Jarvi, Ross,
> Bryce, Richard, Doubleday, Kate, Rose, Megan, Buster, Grant, and Rossol,
> Michael. 2022. "ARPA-E PERFORM datasets". United States.
> https://dx.doi.org/10.25984/1891136. https://data.openei.org/submissions/5772.

## Scope and selection

- Included: ERCOT, 2018, wind, day-ahead, site level only. All of these files
  come from one generation process with one unit (MW), one shape and one
  dtype.
- Excluded: BA-level and zone-level aggregates, intra-day and intra-hour
  horizons (intra-hour uses a different ML model), solar, load (a different
  deep-learning plus Gaussian generator), and other ISOs and years.
- Selection: sort the 264 keys by code point and keep every 5th (indices 0, 5,
  ..., 260), which gives 53 sites. `discover.sh` documents the rule, and
  `sites.tsv` pins each key, its byte size and its single-part ETag (MD5).
- Download: 53 files, 307,494,530 bytes. Primary output: 53 x 867,240 values
  = 45,963,720 float64 values, 367,709,760 bytes.

## File structure and decoding

`scripts/perform_h5.py` is a pure-stdlib HDF5 reader restricted to the
structure NREL used. It reads superblock v0 and v1 object headers, then walks
the symbol-table root group (B-tree type 0, SNOD, local heap) to find the
datasets `forecasts`, `forecast_time`, `issue_time` and `meta`. For
`forecasts` it requires:

- dataspace (8760, 99), maxdims equal to dims;
- datatype class 1, size 8, little-endian, precision 64, exponent 52/11,
  mantissa 0/52, bias 1023 (`'<d'`);
- filter pipeline equal to deflate (id 1) alone, with no shuffle or fletcher32;
- chunked layout v3 whose chunk dims are (8760, 99, 8). Exactly one chunk is
  found by walking the v1 type-1 B-tree, which may have internal levels; the
  reader does not assume a fixed address. The chunk sits at offset (0, 0, 0)
  with filter mask 0 and inflates to exactly 6,937,920 bytes.

Note: 8760 x 99 = 867,240, which is the size the probe observed. The card's
"866,240" was an arithmetic slip.

`forecast_time` (fixed 25-byte strings) must be exactly the 8760 consecutive
hours `2018-01-01 00:00:00+00:00` ... `2018-12-31 23:00:00+00:00`. This
confirms the row axis. It is used for validation only and is not emitted.
`issue_time` and `meta` are not emitted.

Any structural deviation (several chunks, other filters, big-endian data, a
different shape, a truncated stream) is fatal. The reader is self-tested at
every build against hand-built synthetic HDF5 files. These cover byte-exact
decoding through B-trees of level 0, 1 and 2, and rejection of two chunks,
two B-tree entries, shuffle, fletcher32, no filter, big-endian data, a chunk
dims mismatch, a bad time axis, a truncated chunk, a truncated file and a
constant matrix.

## Values

Each row is a non-decreasing 99-quantile vector. Values are bounded below by
exact zeros (low percentiles at low wind) and above by plant capacity, where
clipping is visible as repeated maxima. Zeros and clipped values are kept as
they are, because they are part of the material. Missing-value policy: values
are copied bit-exactly. NaN would be preserved and counted, but none is
expected. Build and verify both treat these as fatal: infinite values, more
than 50% NaN, fewer than 1,000 distinct values, a constant range, or more than
1% decreasing adjacent-percentile pairs.

## Realized output (build of 2026-11-30)

- 53 samples, 45,963,720 values, 367,709,760 bytes. Aggregate SHA-256:
  `7cc5a68a99a26d57da8e6bc99ef372665f23b73a6d4ed6868273570341d645b9`.
- No NaN in any site and no decreasing adjacent-percentile pair anywhere.
  10.4% of all values are exact zeros. Only 11.6% of values are exactly
  representable as float32, so the full mantissa is used.
- Per site: about 0.67 to 0.80 million distinct values out of 867,240.
  Maxima are plant capacities from 10 MW to 585.3 MW, and between 2,818 and
  27,476 values per site sit exactly at the maximum (clipping).
  Broadview, below, is the exception.
- One outlier: `Site_broadview_energy_jn_llc` is 56% exact zeros
  (489,060 values), with a maximum of 82.8 MW reached only 105 times and
  378,077 distinct values.
  This is the plant's genuine forecast and is kept unchanged.
  It is the only site whose dominant value covers more than about 23% of its
  values.

## Scripts

- `download.sh`: curl with resume and stall detection, then checks name
  pattern, size, MD5 and HDF5 signature, and runs a full structural decode
  (`perform_h5.py inspect`) of every file.
- `build.sh`: self-test, then decodes every site to
  `samples/<id>/perform_ercot_da_wind_site_percentiles_f64/<Site_name>.f64le.bin`.
  Writes `index/<id>/samples.jsonl` (with shape, site, source key, MD5,
  SHA-256 and value statistics) and `filtered/<id>/build_stats.json`.
- `verify.sh`: re-decodes every download and checks the sample bytes, the
  SHA-256, the index fields and the recomputed statistics. It also checks
  that no two samples are identical and that the manifest's sample_count and
  total_size_bytes match the output.

## Caveats

These are forecasts produced by a model (BMA over the ECMWF ensemble, applied
to WRF-simulated plant power), not measurements. They are a published,
machine-facing NREL operational product, stored natively as float64.
