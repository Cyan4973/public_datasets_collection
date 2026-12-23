# NCEI NOS hydrographic survey sounding depth int16 development

## Outcome

Accepted `ncei_nos_hydro_survey_geodas_sounding_depth_dm_i16`: historic U.S. Coast & Geodetic Survey / NOAA National Ocean Service hydrographic surveys H04001-H10000. Their smooth-sheet soundings were digitized into the NOS Hydrographic Database and NCEI publishes them as one GEODAS xyz file per survey. One sample is the depth column of one survey, stored exactly as little-endian int16 decimetres in native file order.

This family is distinct from the accepted depth families:
- `ncei_tn188_em300_d_datagram_depth_soundings_u16`: modern multibeam swaths.
- `r2r_endeavor_knudsen320br_singlebeam_water_depth_cm_u16`: a 10 Hz singlebeam track in centimetres.

The material here is hand-selected chart soundings taken by lead line, wire and early echo sounder in feet and fathoms. As a result the decimetre codes sit on a sparse imperial lattice (about one integer in three), with a median of 78 distinct values per survey. The order is digitizing order, which jumps between sounding lines.

## Source and rights

- Archive: `https://data.ngdc.noaa.gov/platforms/ocean/nos/coast/<range>/<H>/GEODAS/<H>.xyz.gz`, a gzip CSV with header `survey_id,lat,long,depth,quality_code,active`.
- Discovery (`discover.sh`, run 2026-12-22): 5,269 survey directories in three range listings. A HEAD request on each survey's GEODAS file returned 4,351 x 200 and 918 x 404; the 404s are surveys with no digitized sounding file. Three out-of-range listing duplicates were dropped.
- Pinned list (`sources.tsv`, sha256 `fa8e23e9...`): 4,348 files, 339,296,332 bytes, all Last-Modified 2013-07-29 except one dated 2013-07-26. NCEI publishes no checksums. `download.sh` records the SHA-256 of every fetched file, and the index carries `source_sha256` per sample.
- Download: all 4,348 files fetched, with 0 missing, 0 failed and 0 size drift.
- Rights basis: U.S. Government work, public domain in the U.S. under 17 U.S.C. 105. The surveys were made by USC&GS and NOS, both federal agencies; the ISO record names DOC/NOAA/NOS/OCS/HSD and NCEI. The NCEI ISO record (H09000, fetched and grep-checked on every download) contains only disclaimer text in useLimitation, accessConstraints and otherConstraints:
  - distribution liability;
  - not to be used for navigation;
  - "raw ... released for limited public use as preliminary data to be used only with appropriate caution".

  It states no license and no reuse restriction. The accepted `ncei_tn188_em300_d_datagram_depth_soundings_u16` and `ncei_okeanos_ex1706_em302_n_datagram_beam_pointing_angle_i16` recipes carry the identical "limited public use" text and treat it as a data-quality caveat.

## Shape and conversion

- **Natural record:** one NOS survey (one H-number) is one GEODAS file and one sample. Surveys are never concatenated or split.
- **Parsing:** strict. The header must match exactly; every row must have 6 fields with `survey_id` equal to the H-number, numeric lat/long, an integer quality code and `active` in {0,1}. `depth` must match `^-?\d+\.\d$`.
- **Conversion:** exact, with no float: `dm = sign*(int*10 + digit)`, written as `array('h')` little-endian.
- **Row selection:** only `active == '1'` rows are kept. Inactive rows carry quality codes 17/19/2/0, are NCEI-superseded soundings, and do not duplicate active positions. `quality_code` is not used as a filter; the kept active rows are code 1 except 2 rows with code 9.
- **Whole-survey screens:**
  - `too_few`: fewer than 1,000 active soundings
  - `off_lattice`: less than 75% of values on `round(k*3.048)` dm
  - `low_distinct`: fewer than 10 distinct values
  - `stale_fill`: one value fills more than 50% of the survey
  - `int16_range`
  - `not_one_decimal`
  - `malformed`
  - `duplicate`
- **Not emitted:** positions, survey ids and quality codes.

## Accepted output

| | |
|---|---|
| Pinned surveys decoded | 4,348 |
| Kept surveys (samples) | **2,511** |
| Primary values | **18,944,423** |
| Primary bytes | **37,888,846** |
| Values per survey | min 1,004, p10 1,775, median 5,916, p90 15,768, max 63,472 |
| Distinct values per survey | p10 31, median 78, p90 about 270 (3,608 globally) |
| Value range | -841 .. 32,315 dm |
| Foot-lattice fraction (kept) | p10 0.877, median 0.981 |
| Kept survey years | 1910s 7, 1920s 228, 1930s 977, 1940s 515, 1950s 491, 1960s 256, 1970s 37 |
| Excluded | off_lattice 1,049, too_few 703, int16_range 79, not_one_decimal 2, low_distinct 2, stale_fill 2, duplicate 0 |
| Inactive rows dropped from kept surveys | 3,909,016 of 22,853,439 |
| Strict v2 | STRONG: nearest `gutendex_author_death_year_i16` fdist 0.408, gap_pct -6.82, best_bf 2.60 (top op `zl.tokenize_numeric_sorted`), no clone, fill or interleave flags |

Caveats:
- The deep ocean is under-represented: surveys with any sounding deeper than 3,276.7 m are excluded whole rather than clipped.
- H07700 (Lake Roosevelt, WA) is an inland chart-datum survey made by the same process.
- Survey years are descriptive only, taken from the NCEI ArcGIS layers.

## Judge checks

- **Mechanics:** `gate.py` PASS with no warnings.
- **Reproducibility:** I ran `verify.sh` myself and it passed (84 s). It is an independent csv + `decimal.Decimal` re-derivation of all 4,348 files, with byte equality, index-field, manifest-total and floor checks. `build.sh` reads only local files under `.data/downloads/<id>/`, with ledger SHA-256 checks.
- **Bytes:** I unpacked 8 random samples with `struct`.
  - Values are decimetre depths on the foot/fathom lattice. For example, H06773 is dominated by 658/695/713 dm, which are 36/38/39 fathoms.
  - Negative values are drying heights. Two -84.1 m values in H05060 are published source outliers, not sentinels.
  - Raw rows show the file is not depth-sorted: depth is non-decreasing in about 0.52 of consecutive pairs.
  - Across all 2,511 samples there are no duplicate payloads, histograms, or 400-byte heads or tails.
- **Homogeneity:** across all screened surveys the foot-lattice fraction is bimodal: a metric cluster at 0.30-0.40 (excluded) and an imperial cluster at 0.85-1.0. In the kept surveys at 0.75-0.85, the off-foot values decode as tenths of feet or tenths of fathoms (812 dm = 44.4 fm; 4 dm = 1.3 ft). That is the same imperial process at finer resolution, not a metric mixture.
- **Rights:** I read the ISO record's constraint blocks myself and compared them with the precedent wording in the accepted `ncei_tn188` manifest.
- **Novelty:**
  - `novelty.py --terms` matches only this candidate.
  - `--type`, `--instrument` and `--archive` each return 0.
  - `novelty.py --url` crashed inside the tool on another recipe's malformed URL. A manual grep of every `datasets/` and `staging/` manifest found no other use of `platforms/ocean/nos` or GEODAS.
- **Documentation nit, not blocking:** the README's rights quote leaves out the "limited public use as preliminary data" sentence that the ISO record also contains. The accepted `ncei_tn188` recipe quotes that sentence in full.
