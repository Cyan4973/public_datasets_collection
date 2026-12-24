# Nimbus-7 TOMS V8 Level-3 daily global 360 nm reflectivity, integer percent, int8

Daily global grids of **Lambert-equivalent scene reflectivity (LER) at 360 nm** from the
Nimbus-7 Total Ozone Mapping Spectrometer (TOMS), a backscatter-UV instrument flown by
NASA from late 1978 to May 1993. Reflectivity is retrieved alongside total ozone: it is
the UV brightness of clouds, snow, ice and the surface, in integer percent. The files
are Version 8 Level-3 products (header `NIMBUS-7/TOMS NRT REFLECT GEN:04.119 V8`), on a
fixed 180 x 288 grid (1.0 deg latitude x 1.25 deg longitude). One complete daily grid is
one sample, stored as int8 in the file's own order.

## Attribution and license

Data: NASA/GSFC TOMS Ozone Processing Team, Nimbus-7 TOMS Version 8 Level-3 daily
gridded reflectivity, served by the NASA GSFC Atmospheric Chemistry and Dynamics
Laboratory anonymous archive, https://acd-ext.gsfc.nasa.gov/anonftp/toms/nimbus7/.

Nimbus-7 TOMS is a NASA-led mission. The NASA Earthdata Data Use Guidance
(https://www.earthdata.nasa.gov/engage/open-data-services-software-policies/data-use-guidance)
states: "Unless the content is marked with a use restriction or license ... data
provided from a NASA-led mission are licensed as Creative Commons Zero (CC0)" and
"there are no restrictions on the use of these data". Neither the files nor the archive
README carry a use restriction. The archive `1README.txt` asks: "If these data are
downloaded and used in publication, please give proper credit to NASA/GSFC TOMS Ozone
Processing Team." This is the same basis as the accepted
`gracefo_l1a_lri_phasemeter_quadrant_phase_u64` recipe.

## Source and selection

- Files: `https://acd-ext.gsfc.nasa.gov/anonftp/toms/nimbus7/data/reflectivity/Y<yyyy>/L3_reflc_n7t_<yyyymmdd>.txt`,
  each exactly 162,783 bytes (fixed-width format), last-modified 2004-04-29.
- The archive holds 5,265 Nimbus-7 daily files. Per-year listing counts for 1978..1993:
  55, 336, 366, 365, 364, 365, 366, 365, 365, 365, 366, 365, 365, 365, 366, 126.
  The record has real gaps. 1978 starts on 1 Nov and has 6 missing days. 1979 has 29
  instrument-off days (power saving) and 1982 has 1. 1993 ends on 6 May.
- `discover.sh` (run 2026-12-24) sorted the 16 yearly listings and kept **every 5th
  entry** (listing index 0, 5, ..., 5260). That gives 1,053 files, written to
  `scripts/plan.tsv`. The selection follows the archive listing, not a calendar grid, so
  missing days are never substituted. `download.sh` re-fetches the live listings and
  stops if they no longer reproduce the plan.
- Download: 1,053 x 162,783 = 171,410,499 bytes, plus 16 listings and the 7.6 KB
  `1README.txt`. Requests run one at a time with a short pause.
- Per-file sha256: all 1,053 pinned into `plan.tsv` from the 2026-12-24 download's
  `files.tsv` (each re-hashed from disk when pinned). `download.sh` and `build.sh`
  fail on a mismatch.
- Excluded: the Earth Probe and Meteor-3 TOMS directories (other instruments) and the
  Nimbus-7 ozone, aerosol, UV, monthly-average, zonal-mean and overpass products.

## File format and decode

The file has 3 header lines (day/product, longitude grid, latitude grid). Then come 180
latitude bands, from 89.5 S to 89.5 N. Each band was written by Fortran
`(1X,25I3)` x 11 + `(1X,13I3,A17)`: 11 lines of 25 three-character codes, then a line of
13 codes followed by `   lat =  -89.5`. That is 288 codes per band and 51,840 per file.
The codes are cut as **fixed 3-character fields** after the 1-character pad. They are
never split on whitespace, because fill codes touch (`999999`). A field must be
right-justified with a digit in its last position.

Checks applied in `download.sh` (check-dir), `build.sh` and `verify.sh`:
- The header names NIMBUS-7/TOMS NRT REFLECT GEN:04.119 V8. Its date equals the file
  name and its day-of-year is consistent. The 288-bin longitude and 180-bin latitude
  headers match verbatim.
- The file has 2,163 lines, exact line lengths, and 180 `lat =` labels equal to
  -89.5 + band. Each file yields exactly 51,840 codes.
- Every code is 999 or within -99..998 (the non-fill I3 range). Anything else is fatal.
  Codes 128..998 are valid source values but do not fit int8; see the drop rule below.

Output: each day becomes `samples/<id>/ler_360nm_pct_i8/<yyyymmdd>.bin`. It holds 51,840
int8 values, row-major [180][288], latitude south to north and longitude 179.375 W to
179.375 E, as stored.

## Missing-value policy

- `999` (no data: polar night, orbit gaps, instrument-off swaths) is kept in place as the
  int8 sentinel **-128**, so the fixed grid survives. An I3 field cannot hold -128 (its
  minimum is -99), so the sentinel cannot collide with a real value.
- Days holding **any code above 127** are dropped whole (never clipped), by the same rule
  in build and verify. The first download found 12 such days among the 1,053 planned
  (19790113, 19800330, 19811220, 19820104, 19821231, 19850228, 19850315, 19860504,
  19880925, 19890309, 19920914, 19930402) with maxima 129..209. A re-probe of 19821231
  showed a single pixel (209) above 127 among 42,942 valid ones, i.e. isolated
  outliers far above physical LER. Dropping ~1% of days keeps the int8 representation
  exact for every stored value; verify fails if more than 30 days are dropped this way.
  The build log lists the dropped days with their pixel counts and maxima.
- Days with fill fraction >= 0.80 are dropped, by the same rule in build and verify.
  `filtered/<id>/day_stats.tsv` records every planned day's fill fraction and whether it
  was kept. The build log prints the fill-fraction quantiles. Two days were dropped
  this way: 19800320 (88.4% fill) and 19910428 (89.6% fill).
- Negative reflectivities are real retrieval output and are kept. Most are -1..-12.
  In 20 of the 1,039 kept days the minimum is below -30, down to -98 (19800906). These
  are a handful of isolated pixels near the terminator or the high-latitude edge, the
  negative-side counterpart of the >127 outliers. They fit int8 exactly, so they are
  kept unchanged and not filtered. Values just above 100 (101, 102) occur over bright cloud and
  ice.

## Realized build (2026-12-24)

- Planned 1,053 days. Kept **1,039**: 12 dropped for codes > 127, 2 dropped for fill >= 80%.
- 1,039 x 51,840 = **53,861,760 bytes** of int8. Every year 1978..1993 is present.
- Valid codes over all kept days span -98..126. 22,379 pixels are negative and 332
  exceed 100.
- Fill-fraction quantiles over planned days: min 0.062, p10 0.068, p50 0.132, p90 0.170,
  p99 0.262, max 0.896.

## Probe observations (authoring, 6 days across 1978..1993)

Fill fraction ranged from 7.6% to 21%. Valid codes ran from -63 to 102, with 100..124
distinct valid codes per day. Excluding fill, the most common codes were 7..11 (about
2.2% each). Longitude pixel duplication (runs of 2 or 4 equal codes) appears at high
latitudes, where TOMS footprints are larger than a grid cell.

## Scripts

- `discover.sh`: resolves the plan from the live listings (authoring only).
- `download.sh`: runs the selftest, a liveness check, the listing-vs-plan check, the
  README check, sequential resumable fetches, and a full semantic check of every file
  (`files.tsv` gets the sha256, fill and range of each file).
- `build.sh`: runs `scripts/toms_refl.py build` to write the samples, `samples.jsonl` and
  `day_stats.tsv`.
- `verify.sh`: runs `scripts/verify_toms.py`, an independent decoder with a
  digit-by-digit I3 parse, using the same policy. It checks the samples byte-for-byte,
  the index fields, the manifest totals, that every year 1978..1993 is present,
  degeneracy (at least 20 distinct valid codes per day, no code covering 50% or more of
  all values), and the drop rule.
