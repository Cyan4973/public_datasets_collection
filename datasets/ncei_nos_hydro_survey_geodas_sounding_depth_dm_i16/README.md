# NCEI NOS hydrographic surveys H04001-H10000: GEODAS smooth-sheet sounding depths, decimetres, int16

Historic U.S. Coast & Geodetic Survey (USC&GS) and NOAA National Ocean
Service (NOS) hydrographic surveys, H-numbers H04001-H10000 (field work
roughly 1917 to the early 1980s). Their smooth-sheet soundings were
digitized into the NOS Hydrographic Database, and NCEI publishes them as one
GEODAS xyz file per survey. One sample = the `depth` column of one survey's
`<Hnnnnn>.xyz.gz`, active rows only, in native file order, as integer
decimetres (little-endian int16). Positive = depth below chart datum;
negative = drying height above datum.

## Source and selection

- Archive: `https://data.ngdc.noaa.gov/platforms/ocean/nos/coast/<range>/<H>/GEODAS/<H>.xyz.gz`
  (gzip CSV, header `survey_id,lat,long,depth,quality_code,active`; all files
  Last-Modified 2013-07-29).
- `discover.sh` (run 2026-12-22, documentation only) lists the three range
  directories H04001-H06000, H06001-H08000 and H08001-H10000 (1,792 + 1,516
  + 1,961 = 5,269 survey directories) and HEADs every
  `GEODAS/<H>.xyz.gz`. 4,351 answered 200 and 918 answered 404. Three listing entries outside their range directory were dropped: H04000 (listed under H04001-H06000) and stray 2010 copies of H06000 and H08000 listed under the following range. The canonical 2013 copies are kept. The 404s are surveys with no
  digitized sounding file (many early surveys have only smooth-sheet
  images); they are expected and are not part of the recipe. Survey years
  come from the NCEI ArcGIS NOS hydro survey layers (descriptive only).
- `sources.tsv` pins every survey that answered 200: survey id, range
  directory, exact size, Last-Modified, survey year and URL.
  The pinned list has 4,348 files totalling 339,296,332 bytes (sha256 of `sources.tsv` `fa8e23e9...`, checked by `download.sh`). All files are Last-Modified 2013-07-29, except one dated 2013-07-26. Survey years by decade: 1910s 8, 1920s 313, 1930s 1,336, 1940s 695, 1950s 641, 1960s 495, 1970s 709, 1980s 150 (1 survey without a year). NCEI publishes no checksums; `download.sh` records the
  SHA-256 of every fetched file in `downloads/<id>/download_manifest.tsv`,
  and the index carries `source_sha256` per sample.
- The H10001+ ranges are excluded on purpose: from the 1980s NOS surveys were
  acquired digitally in metres, which would add a dense 0.1 m lattice regime.

## Rights

NCEI states no license. The per-survey NCEI ISO record (survey H09000's
record is fetched and grep-checked by `download.sh` on every run) carries
only liability and not-for-navigation text under `MD_LegalConstraints`:

> Distribution liability: NOAA and NCEI make no warranty, expressed or
> implied, regarding these data, nor does the fact of distribution constitute
> such a warranty. ...
> Not to be used for navigation. Although these data are of high quality and
> useful for planning and modeling purposes, they are not suitable for
> navigation.

The rights basis is U.S.-federal authorship. The surveys were made by
USC&GS and NOS, both federal agencies, and works of the U.S. Government are
not subject to copyright in the U.S. (17 U.S.C. 105). This is the same basis
the accepted `ncei_trackline_usgov_shipboard_freeair_gravity_i16` and
`ncei_tn188_em300_d_datagram_depth_soundings_u16` recipes use.
`download.sh` fails if the ISO record mentions `non-commercial`,
`proprietary`, `all rights reserved` or `copyright`.

## Conversion

Per survey, every decision applies to the whole survey; nothing is clipped
or imputed:

1. The header must be exactly `survey_id,lat,long,depth,quality_code,active`.
   Every row must have 6 fields, `survey_id` must equal the H-number,
   `lat`/`long` must be numeric, `quality_code` must be an integer and
   `active` must be in {0,1}. Otherwise the survey is excluded as
   `malformed`.
2. `depth` must match `^-?\d+\.\d$`, exactly one decimal (`not_one_decimal`
   otherwise). It is converted exactly, with no float:
   `dm = sign * (int(integer part) * 10 + decimal digit)`. Any value outside
   int16 excludes the survey (`int16_range`).
3. Only rows with `active == '1'` are kept. Inactive rows (quality code 17
   in the probes) are soundings that NCEI superseded. `quality_code` itself
   is **not** used to filter; its counts are logged per survey.
4. Screens:
   - `too_few`: fewer than 1,000 active soundings. One survey is one natural
     record; surveys are never concatenated.
   - `off_lattice`: less than 75% of values on the imperial foot lattice
     `{round(k * 3.048)}` dm. 1 ft = 3.048 dm, and whole fathoms (6 ft) lie
     on the same lattice. Metric-lattice surveys are dropped, not mixed in.
   - `low_distinct`: fewer than 10 distinct values.
   - `stale_fill`: a single value fills more than 50% of the survey.
   - `duplicate`: payload identical to an earlier survey.
5. Values are written as `array('h')` little-endian to
   `samples/<id>/sounding_depth_dm_i16/<H>.bin`, in GEODAS file order.

`filtered/<id>/survey_status.jsonl` logs each survey's decision with its
reason, row counts, quality-code counts, distinct count, foot-lattice
fraction, min/max and mode share. The index (`index/<id>/samples.jsonl`)
carries the standard fields plus survey id, survey year, min, max, distinct,
foot-lattice fraction, source URL, size and SHA-256.

`verify.sh` (`scripts/nos_verify.py`) re-decodes every file independently,
using `csv` + `decimal.Decimal` and a precomputed lattice set. It
re-applies the screens and checks the kept set, byte equality, index fields,
non-constancy, at least 50 samples, a median of at least 1,000 values and
the manifest totals.

## Character of the material

- Decimetre codes are sparse: in the probes, 86-100% of values sit on
  `round(k * 3.048)`, about one integer in three. The rest are
  fractional-foot or fractional-fathom soundings and metric conversions.
  Per survey there are tens to a few hundred distinct values.
- File order is digitizing order. Consecutive soundings often jump between
  sounding lines (seen in H07700), so the series has local structure but no
  smooth along-track correlation is claimed.
- Depth ranges vary by survey, from shallow harbours (a few metres, with
  small negative drying heights) to offshore fathom surveys deeper than
  1,000 m (H05255 reaches 1,667.9 m).
- H07700 is an inland survey of Lake Roosevelt (Columbia River reservoir,
  WA). It is still chart-datum soundings by the same process, so it is kept.
- An early Strict v2 probe on 7 surveys (H04374, H04715, H04970, H05255,
  H05700, H07700, H09000) gave verdict STRONG: nearest family fdist 0.443
  (`gutendex_author_death_year_i16`), production gap -8.55%, no clone.

## Realized scope

Build of 2026-12-22. All 4,348 pinned files were downloaded (none missing):

- **Kept: 2,511 surveys**, 18,944,423 int16 values, 37,888,846 bytes.
  Soundings per survey: min 1,004, median 5,916, max 63,472. Distinct values
  per survey: 10th percentile 31, median 78, 90th percentile about 270.
  Foot-lattice fraction: 10th percentile 0.877, median 0.981.
- Survey years of the kept set: 1910s 7, 1920s 228, 1930s 977, 1940s 515,
  1950s 491, 1960s 256, 1970s 37.
- Excluded: 1,837 surveys.
  - `off_lattice` 1,049. Mostly 1960s-1980s surveys (1960s 186, 1970s 602,
    1980s 132) recorded or digitized in metres; their lattice fraction is
    about 0.30-0.37, close to the 1/3 chance level.
  - `too_few` 703.
  - `int16_range` 79. These deep offshore surveys have a sounding deeper than
    3,276.7 m. They are excluded whole and never clipped, so the kept set
    under-represents the deep ocean.
  - `not_one_decimal` 2 (H05514, H08616: two-decimal depths).
  - `low_distinct` 2 (H08561, H08635).
  - `stale_fill` 2 (H06448, H06676).
  - `duplicate` 0.
- Inactive rows dropped from the kept surveys: 3,909,016. Quality codes among
  the active kept rows: code 1 = 18,944,421, code 9 = 2. Quality code is not
  used as a filter.

## Scripts

- `discover.sh`, `scripts/discover_join.py`: how `sources.tsv` was resolved
  (not part of the download/build path).
- `download.sh`: rights check, liveness check, then a sequential download of
  the pinned files (0.2 s delay, retries). Each payload must gunzip and start
  with the GEODAS header. Pinned files that now answer 404 are recorded in
  `missing.tsv` and tolerated up to `MAX_MISSING` (50); size drift is
  tolerated up to `MAX_DRIFT` (50) and logged. Valid files already on disk
  are skipped on re-runs.
- `build.sh` (`scripts/nos_build.py`): decode, screen, write samples, index
  and status log.
- `verify.sh` (`scripts/nos_verify.py`): independent re-derivation.
