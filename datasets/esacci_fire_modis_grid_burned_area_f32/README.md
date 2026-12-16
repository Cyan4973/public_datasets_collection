# ESA Fire_cci MODIS v5.1 grid: monthly global burned area per 0.25° cell (float32)

One sample = one month's global `burned_area` grid from the ESA Fire Climate
Change Initiative **MODIS Fire_cci Burned Area Grid product v5.1** (FireCCI51,
University of Alcalá; CEDA DOI 10.5285/3628cb2fdba443588155e15dee8e5352):
720 × 1440 native float32 values (m², row-major lat × lon, lat north→south
from 89.875, lon east from −179.875), byte-swapped from big-endian to
little-endian, zeros kept, nothing reordered.

| | |
|---|---|
| Samples | 120 (all 12 months of each even year 2002, 2004, …, 2020) |
| Values / sample | 1,036,800 |
| Primary bytes | 497,664,000 (120 × 4,147,200) |
| Download | ≈ 501.8 MB (120 × (32 KiB head + 4,147,200-byte variable range) + licence files) |
| Series | `firecci51_monthly_burned_area_f32` (single primary series) |

## Source and access

- Files: `https://dap.ceda.ac.uk/neodc/esacci/fire/data/burned_area/MODIS/grid/v5.1/{YYYY}/{YYYYMM}01-ESACCI-L4_FIRE-BA-MODIS-fv5.1.nc`,
  anonymous HTTPS with byte-range support. CEDA's catalogue API marks the record
  `accessCategory: unrestricted access`.
- The years 2001–2020 are classic netCDF-3 (CDF-1) files of 95.4 MB each,
  holding 23 layers. `download.sh` fetches only:
  1. bytes 0–32767 (header + lat/lon axes). The SHA-256 of this head is pinned,
     and the Content-Range total must equal the pinned file size;
  2. exactly the `burned_area` variable range `[begin, begin + 4,147,200)`.
     `begin` is read from the parsed header and must equal the pinned value:
     33976 (2002–2016), 33992 (2018) or 33996 (2020). Later processing
     vintages have a slightly larger header, so the offset is never hard-coded
     without this check.
  The other ~91 MB per file (standard error, burnable/observed fractions,
  patch counts, 18 vegetation-class layers) are never downloaded.
- `discover.sh` (author-time) resolved `scripts/inventory.tsv` from the CEDA
  `?json` listings and the parsed heads. The inventory's SHA-256 is pinned in
  `scripts/firecci.py`.

### Month selection rule

All 240 netCDF-3 months (2001–2020) would come to about 995 MB, which is too
close to the 1 GB cap. The pinned rule takes **every month of the ten even
years 2002–2020**, so every calendar month (season) appears ten times, spread
evenly over the record. This rule also leaves out 2019, whose Oct–Dec files
were redacted and reprocessed (see `errata.txt` upstream). 2021–2022 are
netCDF-4 and are outside the rule.

### Checksums

Each burned_area range is checked for size (4,147,200 bytes), for a 206
response carrying exactly the requested Content-Range, for value semantics,
against the pinned head that fixes its offset, and against a **pinned
SHA-256** (`ba_sha256` column of `scripts/inventory.tsv`). The per-range
digests could not be known at authoring time without fetching the whole
payload. They were filled in during the build phase (2026-12-16) from the
driver's first full download, which had already passed every structural and
semantic check. The inventory pin in `scripts/firecci.py` was then updated.
Every download, build and verify run now requires a 64-hex digest for every
month and fails on any mismatch. `download.sh` still writes the observed
digests to `downloads/<id>/burned_area_sha256.tsv`. CEDA's MD5 of each full
file is recorded for documentation only, because full files are not fetched.

## Conversion

Since `numrecs = 1`, the record variable `burned_area` (dims time × lat × lon,
NC_FLOAT, units m2, standard_name burned_area, cell_methods `time: sum`) is
the contiguous range above. It is decoded as 1,036,800 big-endian float32
values and written unchanged as little-endian float32 to
`samples/<id>/firecci51_monthly_burned_area_f32/<YYYYMM>.burned_area.f32`.
`build.sh` uses `scripts/nc3.py` (pure-stdlib netCDF-3 header parser) and
`array.byteswap`. `verify.sh` locates the burned_area descriptor by a raw byte
scan without the parser, decodes with `struct`, byte-compares every sample,
and classifies values by bit pattern. `scripts/selftest_firecci.py` runs first
in both. It builds synthetic CDF-1/CDF-2 headers and checks the parser, the
header checks, the raw scan, the endian conversion and the value policy.

## Missing values, sparsity and value lattice

- The source declares no `_FillValue`, `missing_value`, `scale_factor` or
  `add_offset` for burned_area. This is checked in every file, and any of
  them is fatal. Unburned cells are a real 0 and are **kept**.
- Fatal everywhere: NaN, ±inf, negative values, and values above 7.8e8 m² (no
  0.25° cell is larger). Also fatal: fewer than 1,000 non-zero cells or no
  more than 100 distinct non-zero values in a month.
- **Sparsity** (realized build): 1,643,217 of 124,416,000 values are
  non-zero, so the overall zero fraction is **0.986793**. Non-zero cells per
  sample: min 8,001 (2002-03, zero fraction 0.9923), median 12,983, max
  24,415 (2002-09, zero fraction 0.9765). The fire season shows up
  clearly: the per-calendar-month ranges over the ten years are Mar
  8,001–12,983, Dec 8,948–11,193, Aug 17,009–23,501 and Sep 16,412–24,415.
  The exact `nonzero_count` and `zero_fraction` of each sample are in the
  index, and the totals are in `filtered/<id>/build_stats.json`. The gate's
  "one value ≥ 80%" fill check did not fire in the final gate run (its only
  warning was the integral one below), but the zero dominance is real. The
  zeros are the source's own content (ocean, ice, deserts, unburned land), so
  they are neither dropped nor reordered.
- **Integral values**: non-zero values are whole m², from 53,664 (the smallest
  non-zero value in every one of the 120 months) up to 762,038,272 (2014-01; per-sample
  maxima range from 3.17e8 to 7.62e8, all below the 7.8e8 cell-area bound). They sit on near-multiples of the ~53,664.7 m² MODIS sinusoidal 250 m
  pixel area, because the product sums equal-area burned pixels. The gate's
  "every value integral" warning is therefore expected. The float32 type is
  the source's own storage (NC_FLOAT), not a local widening. The values use
  the upper bytes (up to ~7.6e8, beyond the 16-bit range), and only a few
  thousand distinct values occur per month.

## Homogeneity and novelty

There is one variable, one unit (m²), one algorithm version (FireCCI51 v5.1,
Terra MODIS 250 m), one fixed 0.25° grid and one monthly aggregation. Sibling
layers are excluded. The corpus has no other burned-area family. The nearest
local families are `modis_active_fire_mask_u8` (8-bit MOD14A2 active-fire
classes, a different quantity) and `esacci_sm_combined_daily_soil_moisture_f32`
(same host, different quantity, valid cells only).

## Licence

ESA CCI Fire terms and conditions
(<https://artefacts.ceda.ac.uk/licences/specific_licences/esacci_fire_terms_and_conditions.pdf>,
SHA-256 pinned and re-checked on every download): "The CCI datasets held on
the CCI Open Data Portal may be used by any user for any purpose", provided
the ESA CCI and the Fire CCI project are acknowledged and the dataset DOI is
cited. The file attribute reads `license = "ESA CCI Data Policy: free and open
access"`. The upstream 00README (pinned) points to the same PDF. Its template
line "Please contact the CEDA helpdesk for access" does not match reality:
the catalogue lists the data as unrestricted, and the files are served
anonymously.

Citation: Chuvieco, E.; Pettinari, M.L.; Lizundia-Loiola, J.; Storm, T.;
Padilla Parellada, M. (2018): ESA Fire Climate Change Initiative (Fire_cci):
MODIS Fire_cci Burned Area Grid product, version 5.1. CEDA.
doi:10.5285/3628cb2fdba443588155e15dee8e5352.

## Scripts

- `discover.sh`: author-time inventory resolution (listings + 32 KiB heads).
- `download.sh`: licence artefacts, then heads, then burned_area ranges. The
  range download resumes a partial range by appending the missing tail, and
  curl retries rate-limit (429) and stall errors.
- `build.sh` / `verify.sh`: as described above. Logs are written to
  `$DATA_DIR/logs/esacci_fire_modis_grid_burned_area_f32/`.
