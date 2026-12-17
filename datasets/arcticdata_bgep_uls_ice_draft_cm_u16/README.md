# BGEP moored upward-looking sonar sea-ice draft, 2 s, per mooring-year (uint16 cm)

The Woods Hole Oceanographic Institution's Beaufort Gyre Exploration Project
(BGEP, part of the Beaufort Gyre Observing System) keeps deep-water moorings
A, B, C and D in the Canada Basin. Each mooring carries an ASL Ice Profiling
Sonar on its top float, about 50 m below the surface. The sonar looks up and
measures the draft of the passing sea ice every 2 s for a whole year. WHOI
publishes the processed draft series on the NSF Arctic Data Center as one
package per mooring-year.

- One sample per mooring-year: the complete draft column of
  `uls<YY><m>_draft.dat`, written as raw little-endian uint16 centimetres.
- 20 mooring-years from 2003-2012: two per deployment year and five per
  mooring. That is 311,637,853 values and 623,275,706 bytes. Samples hold
  12.86 M to 18.27 M values (about 298 to 423 days at 2 s).
- License: CC BY 4.0. Each of the 20 package EMLs has `intellectualRights`
  "This work is licensed under the Creative Commons Attribution 4.0
  International License." `download.sh` pins every EML by SHA-256 and
  re-checks the sentence.

## Source and selection

- Solr query `fileName:uls*draft.zip AND -obsoletedBy:*` on
  `https://arcticdata.io/metacat/d1/mn/v2/query/solr/`. Each package also has
  a `.tar.Z` twin of the same file; it is not used.
- Deployment years 2003-2012 have 31 non-obsoleted ZIPs of 43-59 MB each.
  `uls05b` is dropped: it is 3.5 MB, about 22 days, a truncated deployment.
  That leaves 30. Later deployments are excluded:
  - `uls13a` is a legacy `arctic-data.7811.1` object with only an MD5 checksum.
  - From 2014 the ZIPs are about twice as large, and from 2021 the data ship
    as bare `.dat` files of 0.7-1 GB. The cadence or format probably differs,
    so mixing them would risk the homogeneity of the series.
- Taking all 30 would be about 935 MB of output, too close to the 1 GB cap.
  The recipe takes 20 (623 MB):

  | year | moorings | | mooring | years |
  |---|---|---|---|---|
  | 2003 | A, C | | A | 03, 05, 08, 09, 11 |
  | 2004 | B, C | | B | 04, 07, 10, 11, 12 |
  | 2005 | A, C | | C | 03, 04, 05, 06, 07 (all C deployments) |
  | 2006 | C, D | | D | 06, 08, 09, 10, 12 |
  | 2007 | B, C | | | |
  | 2008 | A, D | | | |
  | 2009 | A, D | | | |
  | 2010 | B, D | | | |
  | 2011 | A, B | | | |
  | 2012 | B, D | | | |

- `moorings.tsv` pins, for each mooring-year: the object id, ZIP size and
  SHA-256 (from DataONE system metadata), the member name, uncompressed size
  and CRC-32, the first header line, the expected row count, and the current
  DOI EML with its size, SHA-256 and title. `discover.sh` regenerates the
  table from metadata requests only: the Solr listing, a 128 KiB head and a
  64 KiB tail range of each ZIP, and the EMLs. The license EML is the
  current, non-obsoleted DOI EML in `isDocumentedBy`. The `urn:uuid` resource
  maps carry no rights field.

## Format and decode

- Every ZIP holds exactly one member, compressed with deflate (method 8),
  with no data descriptor and no encryption. No deflate64 occurs, and
  `scripts/uls.py` refuses any member that is not deflate.
- Each member starts with two header lines:
  `%BG 2009-2010 Mooring A: 75 0.002 N, 150 0.110 W` and
  `%date time(UTC) draft(m)`. Data lines are fixed 22-byte rows such as
  `20090930 155522  0.00` (the time is right-justified, the draft is
  `%5.2f`). For all 31 files of 2003-2012, the uncompressed size minus the
  header is an exact multiple of 22. That gives a pinned row count; for
  `uls09a` it matches the EML abstract's "15664970 samples" exactly.
- Build streams the member through `zipfile` (it is never loaded whole), so
  the CRC-32 is checked at EOF. Each line is split, and the draft text `I.FF`
  must match `^[0-9]{1,3}\.[0-9]{2}$`. It becomes `I*100+FF` cm by digit
  concatenation, with no float rounding. Dates and times are parsed to check
  the calendar and the 2 s cadence.
- Verify re-derives every sample with a different parser (`TextIOWrapper`,
  `float()`, a lattice check `round(x*100)` that re-formats back to the same
  text, and `datetime` arithmetic). It requires identical bytes and recomputes
  the index statistics.

## Missing values, gaps, odd values

- No rows are dropped, imputed or clamped. uint16 cannot hold negatives, so
  any negative draft is **fatal** rather than silently clamped. The same goes
  for NaN or other text, sentinels, off-lattice values, malformed lines and
  header variants. The authoring probes covered the first 1.14 M rows of
  `uls05c` and 1.25 M rows of `uls11b` and found none of these, all steps
  exactly 2 s, and all values in 0..1828 cm. In the source, open water is
  exactly `0.00`.
- Realized full build (all 311,637,853 rows): no negative, NaN, sentinel,
  off-lattice or malformed values and no header variants. Every row count
  equals the pinned count, the range is 0..3045 cm, and 5 values exceed
  3000 cm (all in `uls12b`). Zero fraction per sample runs from 0.09%
  (`uls03a`) to 25.5% (`uls08a`). In 2003-2005 open water mostly appears as
  small values of 3-10 cm (mode 6 cm in `uls03a`) rather than exact 0.
  Nothing saturates: the maximum value occurs 1-7 times per sample.
- Realized time gaps, 2,381 irregular steps in total. Eight samples have none
  and four (`uls05a`, `uls05c`, `uls08d`, `uls11a`) have one ~30 min (1804 s) step. The others are:
  - `uls07b`: one 4.98-day hole.
  - `uls08a`: 149 steps of 3 s, plus 6 holes of up to 2.4 days.
  - `uls09a`: one 7580 s hole.
  - `uls09d`: 1,800 steps of 50 s and 127 of 3 s.
  - `uls10b`: 54 steps of 1 s, plus holes of up to 2.65 days.
  - `uls10d`: 160 steps of 1 s.
  - `uls11b`: 13 holes totalling about 17 days.
  - `uls12b`: 62 steps of 1 s.

  No backward or duplicate timestamps occur. The values are kept in row
  order across gaps.
- If a full file breaks this policy, the build fails loudly. The policy is
  then revised explicitly (for example, by dropping that mooring-year) rather
  than worked around.
- Time steps other than 2 s are kept as-is. `samples.jsonl` counts them per
  sample (`gap_count`, `max_time_step_s`, `missing_seconds_in_gaps`,
  `nonpositive_time_steps`). Every irregular step is listed in
  `index/<id>/time_gaps.jsonl`. Time is therefore auxiliary metadata,
  reconstructable from `start_utc`, the 2 s steps and the gap list. No time
  series is emitted.
- Per sample, the index also records `zero_count` and `zero_fraction` (open
  water), `min`, `max`, `distinct_values`, `mode_value`, `mean_cm` and
  `values_over_3000cm` (keels over 30 m, reported but not filtered).
- Verify fails on constant samples, on samples with more than 95% zeros, and
  on samples with fewer than 200 distinct values.

## Notes and risks

- Homogeneity: the series has one instrument class, one program and
  processing chain, one unit and lattice (0.01 m), and one 2 s cadence. It
  is a single series (draft only). Moorings differ in ice regime (B is
  further north and has more ice), but the quantity and its generation
  process are the same. They are not sibling channels of one record.
- Strict v2 risk: the series is strongly autocorrelated and piecewise smooth,
  like other level series (gage height, tides). The exact-zero open-water
  runs, the floor at 0 and the heavy keel tail should set it apart, but this
  is unproven until the gate runs. The zero fraction varies by year and is
  reported per sample.
- Download is about 1.05 GB: 20 ZIPs plus 231 KB of EMLs. The output is
  623 MB.

## Scripts

- `download.sh`: self-test; Solr check of the pinned objects; for each
  mooring-year, fetch and check the EML (size, SHA-256, CC BY sentence,
  title), then the ZIP (`curl -C -` with stall detection, size, SHA-256,
  single deflate member with the pinned size, CRC and header).
- `build.sh`: writes the samples to
  `samples/<id>/bgep_uls_ice_draft_cm_u16/uls<YY><m>_draft_cm.u16le.bin`,
  plus `index/<id>/samples.jsonl`, `index/<id>/time_gaps.jsonl` and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh`: independent re-derivation and checks, as described above.
- `discover.sh`: regenerates `moorings.tsv`.
