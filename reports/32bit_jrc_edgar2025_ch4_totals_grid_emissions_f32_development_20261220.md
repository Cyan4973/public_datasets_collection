# JRC EDGAR 2025 CH4 TOTALS emission gridmap float32 development

## Outcome

Accepted `jrc_edgar2025_ch4_totals_grid_emissions_f32` from the European Commission JRC EDGAR 2025 GHG release of September 2025.

This is the corpus's first gridded anthropogenic emission inventory. Other JRC material in the corpus comes from GHSL (built-up volume u32, population f64), a different product line. The nearest family in Strict v2 is the Global Wind Atlas wind speed f32 at fdist 0.638, so the verdict is STRONG.

## Source and rights

- Source: JRC open-data FTP mirror, `https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/EDGAR/datasets/EDGAR_2025_GHG/CH4/TOTALS/emi_nc/EDGAR_2025_GHG_CH4_<YYYY>_TOTALS_emi_nc.zip`
- Years: the 28 even years 1970, 1972, ..., 2024 (fixed list; all 55 years would be about 1.43 GB)
- Download: 28 zips, 455,236,913 bytes. Size, SHA-256 and Last-Modified (2025-09-26) of each are pinned in `sources.tsv`.
- Licence: CC BY 4.0.
  - `copyright.txt` in the EDGAR datasets directory: "Any copyright and/or sui generis right on the dataset is licensed under the Creative Commons Attribution 4.0 International (CC BY 4.0) licence. Reuse is allowed provided appropriate credit is given and any changes are indicated."
  - The EDGAR 2025 dataset page says the same: "Unless otherwise noted, all material owned by the European Union is licensed under ... CC BY 4.0".
  - Its only noted exception, CC BY-NC-ND 4.0, applies to IEA-EDGAR CO2 (v4). That product is not used here.
  - The readme credits IEA World Energy Balances ("All rights reserved") as input activity data. That is not the published CH4 emission estimate.
- Credit: EDGAR 2025 GHG, European Commission JRC (https://edgar.jrc.ec.europa.eu/dataset_ghg2025); Crippa et al. 2025, doi:10.2760/9816914.

## Shape and conversion

Each natural record is one yearly TOTALS netCDF4/HDF5 file (netCDF 4.8.1 / HDF5 1.12.1) inside its zip. The sample is the file's complete `emissions` variable:

- 1800 latitude x 3600 longitude cells
- IEEE float32 little-endian, units `Tonnes` (readme: "ton substance / 0.1degree x 0.1degree / year")
- Data Layout v3 contiguous, no filter pipeline, `_FillValue` NaN

The recipe reads the file with the pinned pure-stdlib `h5lite.py`, which is byte-identical to the accepted cloudnet recipe's reader. It asserts the following, and any deviation is fatal:

- the root links are exactly lat, lon and emissions;
- the global attributes and the variable attributes are the pinned values, including `year`;
- the variable has the expected dataspace and the exact datatype;
- it has no filter pipeline and a contiguous layout of 25,920,000 bytes;
- the lat and lon lattices are exact.

It then copies the 25,920,000 bytes from layout address 51,249 unchanged. Rows run south to north (-89.95 to 89.95) and columns west to east (-179.95 to 179.95).

Missing-value policy:

- Exact zeros (no source in the cell) are kept.
- NaN or infinity is fatal. None occur.
- Negative cells are kept as stored, but a grid with more than 1000 of them, or with negative mass above 0.1% of its sum, is fatal. Only 2024 has any: 2 cells summing to -6,407.37 t.
- Each grid's `math.fsum` must match its `global_total` attribute to within half a unit of the last printed digit.

## Accepted output

- Primary samples: 28 (one per even year)
- Values per sample: 6,480,000 (1800 x 3600)
- Primary values: 181,440,000
- Primary bytes: 725,760,000
- Exact-zero share per year: 0.3377-0.3464
- Maximum value: 5.11e6 t (1970) to 9.28e6 t (2024)
- Smallest positive value: 2.63e-15 t
- Minimum value: -4,384.34 t (2024 only)
- Grid sums equal `global_total` in every year: 205.4182 Mt (1970) to 332.8927 Mt (2024)
- Distinct values in the stride-8 subsample: 488,930-499,319 per year
- Payload offset: 51,249 in every year

## Judge checks

- **Gate:** `gate.py` PASS with no warnings. `verify.sh` re-run by me exits 0 (28 samples, 725,760,000 bytes). build.sh and verify.sh read local files only, and `edgar.py` imports no network modules.
- **Byte decoding:** I decoded 1970, 2000 and 2024 independently with struct/array.
  - Orientation and geography are right. The sum below 60S is about 16-40 t, while 20-50N holds 1.2e8-1.7e8 t.
  - Spot cells are plausible: Delhi about 17,000-20,000 t, Shanxi coal about 4,500-8,800 t, mid-Pacific shipping about 1e-3 t, and the Permian Basin rising from 122 t to 2,511 t between 1970 and 2024.
  - The 2024 negatives sit in the Sabinas coal basin, Coahuila, Mexico (27.65N -101.25E, 28.45N -100.65E), with positive neighbours, which points to a coal-mine-methane correction artefact in the source.
- **Width honesty:**
  - Only 0.06-0.07% of nonzero values have their low 13 mantissa bits zero, and all 256 low-byte values occur, so the data are not widened f16 or bf16.
  - Nonzero exponents span about 70 binades.
  - Every nonzero value round-trips from a 6-significant-digit decimal (at 5 digits only about 10% would). This decimal lattice was applied by JRC before publication, not by the recipe.
- **Near-duplicates:**
  - Adjacent even years share only 0.002-0.02% bit-identical nonzero cells.
  - Per-cell log ratios take about 10k-20k distinct values per 115k sampled cells, so the grids are not uniform scalings.
  - 1970 against 2024 has a p05..p95 log10 ratio of -0.52..+1.19.
- **Licence:** I read the fetched `copyright.txt` and the EDGAR 2025 dataset page. CC BY 4.0 covers EU-owned EDGAR material, and the NC-ND exception is limited to IEA-EDGAR CO2.
- **Novelty:**
  - `novelty.py --terms` matches 'edgar' only to SEC filings, and no emission-inventory grid exists locally, in the registry, in the ledger or downstream.
  - `--type/--instrument/--archive` returns 0/0/0.
  - `novelty.py --url` crashed on a malformed URL in an existing recipe (a tool bug, unrelated to this candidate), so I grepped manifests instead: jeodpp is used only by the GHSL recipes.
- **Strict v2:** STRONG. Nearest family gwa_v4 at fdist 0.638 and d_bf 0.756; best_bf 1.274; gap -1.5%. No redundant series, sibling clones, fill warnings or interleave warnings.
