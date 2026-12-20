# JRC EDGAR 2025 GHG CH4 TOTALS annual emission gridmaps (float32)

Global annual anthropogenic methane emissions per 0.1 x 0.1 degree cell
(tonnes CH4 per cell per year, all sectors summed: `TOTALS`) from the
European Commission JRC **EDGAR 2025 GHG** release (September 2025).
One sample = the full `emissions` variable of one yearly netCDF file:
1800 x 3600 float32 = 6,480,000 values = 25,920,000 bytes, emitted unchanged.

- Years: the 28 even years 1970, 1972, ..., 2024 (fixed list; all 55 years
  would be about 1.43 GB, over the 1 GB cap).
- Realized output: 28 samples, 181,440,000 values, 725,760,000 bytes.
- Download: 28 zips, 455,236,913 bytes total (pinned in `sources.tsv`).

## Source and licence

- Files: `https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/EDGAR/datasets/EDGAR_2025_GHG/CH4/TOTALS/emi_nc/EDGAR_2025_GHG_CH4_<YYYY>_TOTALS_emi_nc.zip`
- Licence: CC BY 4.0, per
  <https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/EDGAR/datasets/copyright.txt>:
  "Any copyright and/or sui generis right on the dataset is licensed under the
  Creative Commons Attribution 4.0 International (CC BY 4.0) licence. Reuse is
  allowed provided appropriate credit is given and any changes are indicated."
- Credit: **EDGAR 2025 GHG, European Commission JRC**
  (<https://edgar.jrc.ec.europa.eu/dataset_ghg2025>); Crippa et al., GHG
  emissions of all world countries - 2025 Report, doi:10.2760/9816914.
- Units (release readme): "Yearly Emissions gridmaps in ton substance /
  0.1degree x 0.1degree / year for the .NetCDF files with longitude and
  latitude coordinates referring to the cell center of each grid-cell."
- Changes: none to the values; the netCDF container is removed.
- Caveat: the readme says EDGAR's energy-sector activity data are mainly
  based on IEA data ("All rights reserved, as modified by JRC"). The CH4
  gridmaps are JRC-derived estimates released under the CC BY 4.0 notice; the
  IEA-EDGAR CO2 products are deliberately not used.

## Decode

Each zip holds `_readme.html` and `EDGAR_2025_GHG_CH4_<YYYY>_TOTALS_emi.nc`
(netCDF 4.8.1 / HDF5 1.12.1). The file has root links `lat` (f64 1800),
`lon` (f64 3600) and `emissions` (1800, 3600). `emissions` is IEEE float32
LE, Data Layout v3 **contiguous**, no filter pipeline, `_FillValue` NaN, units
`Tonnes`, plus a `global_total` attribute (e.g. `316.63Mt`).
`scripts/edgar.py` reads it with `scripts/h5lite.py` (a byte-identical copy of
the accepted cloudnet recipe's reader), asserts all of the above, and copies
the 25,920,000 bytes at the layout address. Any change (chunking, deflate,
other dtype or shape) is fatal.

Rows run south to north (lat -89.95 .. 89.95), columns west to east
(lon -179.95 .. 179.95). The coordinate arrays are only validated.

## Missing values and checks

- Exact zeros (about 34% of cells) are real "no source" cells and are kept.
- NaN/inf (the declared fill) are fatal; none were seen.
- Negative cells are kept as stored but bounded (<= 1000 cells and negative
  mass <= 0.1% of the grid sum, else fatal). 1970-2022 have none; the 2024
  grid has exactly 2 (sum -6407.37 t, min -4384.34 t, identical over four
  fetches), a source artefact. `negative_count` / `negative_sum_tonnes` are in the index.
- Grid sum must match `global_total` (2020: 316.6313 Mt vs `316.63Mt`).
- Zero fraction 0.05..0.80, nonzero variance, >= 100,000 distinct values in a
  stride-8 subsample, no identical grids.

`verify.sh` locates the payload by walking the HDF5 messages itself,
re-reads it from a streamed zip member, compares it byte for byte with the
sample, and recomputes statistics with a different code path.

## Probe (2020 file)

6,480,000 values, NaN 0, zero 2,188,426 (33.8%), 2,757,990 distinct, nonzero
min 6.82e-15, p50 0.028, p99 883, max 8,888,230 t.

## Scripts

- `download.sh`: selftest, licence/readme check, liveness range GET, then
  resumable per-year fetch + `edgar.py check-zip` validation.
- `build.sh`: selftest + `edgar.py build` (local files only).
- `verify.sh`: `edgar.py verify`.
