# OSI SAF Daily Sea Ice Type (OSI-403), Northern-Hemisphere `ice_type` grids (int8)

This recipe collects the EUMETSAT OSI SAF Global Sea Ice Type product
(OSI-403, now OSI-403-d, doi:10.15770/EUM_SAF_OSI_NRT_2006). It is produced by
met.no and DMI and classifies each 10 km polar-stereographic cell of the
Northern Hemisphere every day. Classification is Bayesian, on passive-microwave
features (SSMIS/AMSR2, AMSR3 from 2026) plus ASCAT scatterometer backscatter.
The codes:

| code | meaning |
|---|---|
| 1 | open water (no ice or very open ice) |
| 2 | first-year ice |
| 3 | multi-year ice (survived a summer melt) |
| 4 | ambiguous ice type |
| -1 | `_FillValue`: land and cells outside the analysis |

- **Scope.** We take the 1st and 15th of every month from 2005-03 (the start of
  the archive) to 2026-11, which gives **522 daily grids**. In the 2026-12-21
  catalog snapshot every month has both days, so no fallback day is used.
- **Output.** One raw int8 file per day,
  `samples/<id>/ice_type_nh_i8/ice_type_nh_YYYYMMDD.bin`. Each holds 1120 × 760 =
  851,200 values in stored row-major (yc, xc) order, north row first. Total:
  444,326,400 bytes. The index is `index/<id>/samples.jsonl`.
- **Download.** 522 DAP2 binary subsets of 851,392 bytes each (444,426,624 B)
  plus 522 DAS texts (about 3.4 MB), roughly 448 MB in all. The whole netCDF
  files (9-16 MB each, about 6 GB) are not fetched.
- **Excluded.**
  - The Southern Hemisphere product (from 2021): a different grid and regime.
  - Every other variable: `confidence_level`, `status_flag`, `uncertainty`,
    `param_used`, the orbit counts and the coordinates.

## Product versions (pinned per file in `file_list.tsv`)

| product_id | version | files | dates (selection) |
|---|---|---|---|
| OSI-403 | 3.1 | 253 | 2005-03-01 .. 2015-09-01 (2005-2011 reprocessed in 2012) |
| OSI-403 | 4.0 | 121 | 2015-09-15 .. 2020-09-15 |
| OSI-403 | 5.1 | 17 | 2020-10-01 .. 2021-06-01 |
| OSI-403-d | 5.0 | 99 | 2021-06-15 .. 2025-07-15 |
| OSI-403-d | 5.1 | 26 | 2025-08-01 .. 2026-08-15 |
| OSI-403-d | 6.0 | 6 | 2026-09-01 .. 2026-11-15 |

Several things hold across all versions, and download, build and verify
check them per file:

- the variable, its codes (`flag_values 1, 2, 3, 4` with the same
  `flag_meanings`), the `_FillValue` (Int16 -1 on a signed Byte), the dims
  (yc = 1120, xc = 760) and the polar-stereographic projection (lon0 -45,
  lat_ts 70, a 6378273);
- any other (product_id, version) pair is fatal.

Known differences between versions:

1. **Summer classes.** From v4.0 on, the ice-covered area in the melt season
   (about mid-May to September) is set to 4 ("ambiguous due to season"), so
   summer grids hold mainly {1, 4, -1}. v3.1 still classifies first-year and
   multi-year ice in summer.
2. **Grid coordinates.** From v5.0 on, the `xc`/`yc` coordinate variables
   describe the same 760 × 1120 extent with cell centres offset by about half a
   cell (-3840.0 vs -3845.0 km for the first xc). The array shape is unchanged.
3. **Fill share.** Land and outside cells cover about 59.9 % in early v3.1
   files and about 51-54 % in later ones.

These versions are one operational product line, so the recipe keeps them as
one series. A reviewer who wants strict algorithm homogeneity could restrict
the series to a single version era. The 3.1 era alone has 253 grids.

## License

**CC BY 4.0.** The product page https://osi-saf.eumetsat.int/products/osi-403-d
states "Licensed under CC BY 4.0 by EUMETSAT" and "Attribution: You must
include attribution to EUMETSAT OSI SAF". The site footer says "The EUMETSAT
OSI SAF products are made available without charge under a CC-BY-4.0 licence."
The THREDDS catalog rights text grants use "to every interested user, free of
charge" with the credit "copyright (year) EUMETSAT".

OSI-403-d files carry the same terms in a global `license` attribute, and the
scripts require it. The older OSI-403 files have no `license` attribute, only
`copyright_statement` and `distribution_statement "Free"`. For them, the product
page and the catalog are the evidence.

Cite as: *EUMETSAT OSI SAF, Global Sea Ice Type (2005), OSI-403-d,
doi:10.15770/EUM_SAF_OSI_NRT_2006. Copyright EUMETSAT.*

## Decode

The OPeNDAP request `<file>.nc.dods?ice_type.ice_type` returns, in order:

1. the DDS
   `Dataset { Structure { Byte ice_type[time = 1][yc = 1120][xc = 760]; } ice_type; } <path>;`;
2. `Data:\n`;
3. the XDR big-endian uint32 element count (851,200), twice;
4. the 851,200 raw bytes. That is a multiple of 4, so there is no padding.

Every response is exactly 851,392 bytes. Two fetches of the same file were
byte-identical.

The DAP Byte with `_Unsigned = "false"` is the netCDF signed byte, so the bytes
are written unchanged: 0xFF is int8 -1. No remapping is applied.

The two parse paths are independent:

- **Build** scans forward for `\nData:\n`, compares the whole DDS
  (whitespace-normalized) with the expected text, checks both counts and the
  exact body length, and profiles the values with a 256-bin histogram.
- **Verify** slices the payload and counts from the end of the response,
  regex-parses the DDS declarations (exactly one array, Byte `ice_type`, dims
  time = 1, yc = 1120, xc = 760, dataset name equal to the file path), counts
  values with `bytes.translate`/`count` and an int8 unpack, and byte-compares
  every sample.

`scripts/selftest.py` builds synthetic DAS and DAP2 responses and runs before
download, build and verify. It checks:

- that both parse paths decode exactly;
- that wrong `flag_values`, fill, meanings, version, product pair, date,
  projection, a missing OSI-403-d license, or a truncated DAS are rejected;
- that a wrong dataset name, wrong counts, a truncated or extended body, wrong
  dims, type or variable, or a missing `Data:` marker are rejected;
- that out-of-domain values (0, 5, -2) and degenerate grids are rejected.

## Missing values and degeneracy

`-1` is preserved. Build and verify reject the following:

- any value outside {1, 2, 3, 4, -1};
- a grid with no fill;
- any value covering 80 % or more of a grid;
- fewer than 1,000 open-water cells, or fewer than 1,000 ice cells (2 + 3 + 4).

At series level, verify also rejects duplicate grids, a series missing any of
the five codes, and a series where fewer than half the grids contain
multi-year ice.

Probe profiles (fill / 1 / 2 / 3 / 4):

- 2005-03-01 (v3.1): 509,870 / 231,436 / 73,078 / 28,867 / 7,949
- 2008-07-15 (v3.1): 447,358 / 341,580 / 51,998 / 707 / 9,557
- 2018-08-01 (v4.0): 437,571 / 363,230 / 0 / 0 / 50,399
- 2025-03-01 (v5.0): 458,582 / 280,375 / 87,405 / 20,070 / 4,768
- 2026-11-15 (v6.0): 453,606 / 324,896 / 32,320 / 36,654 / 3,724

zlib -9 compresses a grid to about 15-20 KB, roughly 45:1. The material is very
run-heavy.

## Scripts

- `discover.sh`: documents how `file_list.tsv` was produced, from 261 monthly
  catalogs and 522 DAS texts. Metadata only; not part of the download path.
- `download.sh`: checks the pinned sha256 of `file_list.tsv`, runs the
  self-test, then fetches the DAS and DAP responses with curl. It uses at most
  3 parallel transfers, retries, stall detection and up to 6 passes, and deletes
  and re-fetches any invalid response. It then validates every pair and writes
  `downloads/<id>/sha256.tsv`.
- `build.sh` / `verify.sh`: work from local files only. Logs go to
  `.data/logs/<id>/`.

## Novelty

There is no sea-ice-type family in `datasets/`, `attempts/dataset_status.tsv` or
`pipeline/candidates.tsv`. The nearest local families:

- `noaa_ims_snow_ice_cover_u8`: an IMS analyst surface-category grid
  (water/land/ice/snow), 4 km.
- `nsidc_g02172_nic_weekly_ice_chart_total_concentration_u8`: NIC chart
  concentration codes.
- `osisaf_cdr_v3p1_nh_sea_ice_conc_centipercent_i16`: the same provider but a
  different product and quantity (concentration).

Like IMS, this recipe is a categorical class raster, here one that separates
ice age classes. Whether it is distinct enough at the byte level is for the
Strict v2 gate to decide.
