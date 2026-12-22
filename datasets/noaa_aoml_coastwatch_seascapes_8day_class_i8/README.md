# NOAA AOML CoastWatch / OSU 8-Day Global Dynamic Pelagic Seascapes: CLASS grids, int8

The Kavanaugh et al. dynamic seascape product (U.S. MBON) sorts each ~5 km
ocean cell of each 8-day composite into one of 33 named pelagic habitat
classes. The classifier is a hierarchical, topology-preserving one run on
satellite SST, salinity, chlorophyll-a, CDOM, nFLH, PAR and absolute dynamic
topography. This recipe collects **31 complete global composites** of the
native `CLASS` byte variable from the NOAA AOML CoastWatch ERDDAP
(`noaa_aoml_seascapes_8day_360`, reprocessed with MODIS-Aqua R2022.0 on
2024-09-29).

| | |
|---|---|
| Series | `seascape_class_i8` (primary, `native_numeric`) |
| Sample | one composite: `CLASS[time][3600 lat][7200 lon]`, 25,920,000 int8 values |
| Values | 1..33 = seascape class (CLASS `flag_meanings`), 0 = `_FillValue` (land, cloud gaps, no data; 54-65 %) |
| Selection | every 36th of the 1,088 composites (indices 0..1080, 2002-08-29 .. 2026-05-01), about 288 days apart, so the picks cycle through the seasons |
| Totals | 31 samples, 803,520,000 bytes |
| Download | 31 × ~25.97 MB netCDF-3 files (~805 MB) plus a 23 KB time-axis CSV |

## Source and license

- ERDDAP dataset page: https://cwcgom.aoml.noaa.gov/erddap/griddap/noaa_aoml_seascapes_8day_360.html
- Metadata (license, variables, axes): https://cwcgom.aoml.noaa.gov/erddap/info/noaa_aoml_seascapes_8day_360/index.html
- Upstream THREDDS aggregation: https://cwcgom.aoml.noaa.gov/thredds/dodsC/SEASCAPE_8DAY_360/SEASCAPES.nc

The dataset `license` attribute is on the info page and inside every
downloaded file, and the scripts check it verbatim:

> The data may be used and redistributed for free but is not intended for
> legal use, since it may contain inaccuracies. Neither the data Contributor,
> ERD, NOAA, nor the United States Government, nor any of their employees or
> contractors, makes any warranty, express or implied, [...]

This is the standard NOAA ERDDAP free-use-and-redistribution grant, not a
named CC licence. Producers: NOAA AOML CoastWatch (J. Trinanes) and Oregon
State University (M. Kavanaugh), with USF, NASA, UAF, IOOS and NMS. Cite:
Kavanaugh et al. (2016), *ICES J. Mar. Sci.* 73(7), doi:10.1093/icesjms/fsw086.

## How it works

- `discover.sh` was run once on 2026-12-22. It fetched the time axis
  (`evenlySpaced=false`, so no stamp is computed) and wrote `composites.tsv`
  with every 36th stamp copied verbatim. One payload SHA-256 is pinned in that
  file: index 576 (2015-04-07), which was fetched twice at full resolution and
  gave identical bytes both times.
- `download.sh` checks the pinned `composites.tsv` and runs the self-test. It
  then re-fetches the time axis and requires every pinned stamp to still sit at
  its index. Next it fetches, one request at a time with a pause between them:

  `.../noaa_aoml_seascapes_8day_360.nc?CLASS[(<iso>)][(-89.975):1:(89.975)][(0.025):1:(359.975)]`

  Each response is validated before it is kept. ERDDAP generates responses on
  the fly (chunked, with a per-request `history` attribute), so bad or partial
  files are re-fetched whole instead of being resumed. At the end, file and
  payload SHA-256 values are recorded in `sha256.tsv`.
- `build.sh` uses `scripts/nc3.py`, a pure-stdlib netCDF-3 header parser, to
  find CLASS's `begin` offset and `vsize`. It checks:
  - dims are exactly 1×3600×7200
  - the variables are time/latitude/longitude/CLASS, laid out contiguously,
    and CLASS ends exactly at EOF
  - CLASS is NC_BYTE, with `_FillValue` byte 0 and `flag_values` 1..33
  - the title, reprocessing tags and license are the expected ones
  - the time value equals the requested stamp
  - the latitude axis is ascending and both axes lie on the expected lattice
  - every value is in 0..33

  It then writes the 25,920,000 bytes unchanged: rows run from the south pole
  north and are not flipped, and longitude starts at 0.025°E.
- `verify.sh` re-derives each sample, cross-checking the header slice against
  the file's trailing bytes, and byte-compares it with the output. It recounts
  values with a different method, unpacks them as int8, re-applies the fill and
  degeneracy policy, checks the index and the manifest totals, rejects
  duplicates, and requires all 33 classes to appear across the series.

## Missing values and degeneracy

The fill value 0 is kept. Any of the following is fatal, and none of the 31
picks comes close (strided probes showed 55.0-64.6 % fill and 29-33 classes per
composite):

- 80 % or more fill
- fewer than 20 classes
- one value covering 80 % or more of cells
- a value outside 0..33

A failing composite stops the recipe. It is never silently swapped for another.

## Notes and caveats

- **Homogeneity.** All samples come from one product (8-day,
  `SEASCAPE_8DAY_360`), one reprocessing (R2022.0) and one grid, and share one
  33-class dictionary and one fill code. The monthly seascape product is never
  mixed in, and the float probability variable `P` is not fetched.
- **What the codes mean.** The values are categorical. They come from a
  topology-preserving map, so neighbouring codes tend to be similar regimes,
  but there is no strict magnitude order. Large uniform areas (land fill, gyre
  classes) sit next to speckled class boundaries and cloud gaps.
- **Nearest existing families.** These are other categorical rasters, but
  their material differs: Köppen-Geiger land climate classes (static, 0.1°),
  OSI SAF sea-ice type (4 classes, polar only), NOAA CRW bleaching alert
  levels (ordinal heat stress) and Sentinel-2 scene classification.
- The 2025-06 and 2026-05 picks have more fill (about 64 %) than earlier
  years (55-60 %).
