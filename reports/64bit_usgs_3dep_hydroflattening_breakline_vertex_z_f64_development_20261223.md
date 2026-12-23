# USGS 3DEP hydro-flattening breakline vertex Z float64 development

## Outcome

Accepted `usgs_3dep_hydroflattening_breakline_vertex_z_f64` after two repair cycles.

- Cycle 1 dropped two files: the degenerate VA Norfolk Tidal_Waters file (36 value runs in 452,685 values) and the whole-metre-integer NM Northeast B2 lakes file. Two shared build/verify rules now handle these cases: whole-metre share < 0.5, and value runs ≥ max(50, n/1000).
- Cycle 2 dropped feet-valued files. These pair a State Plane foot PROJCS with a "Meter" VERTCS. IL_BondCo_2015 has Z 407–627, while Bond County water is about 124–191 m and the vendor XML says altunits=feet. `unit_decision()` now rejects that pairing, and the 3 affected rows were removed from `sources.tsv`.

This is the first breakline (vector water-surface elevation) family in the corpus. Existing prd-tnm recipes take 3DEP LAZ point fields (scan angle i16, return number u8, X i32) and NHD route measures. Elevation otherwise appears only as DEM rasters at 16/32 bits.

## Source and rights

- Source: USGS The National Map staged products, anonymous S3 bucket `prd-tnm`, `StagedProducts/Elevation/metadata/<project>/<subproject>/breaklines/`.
- Discovery listing of 2026-12-23 found 735 projects, 2,141 breaklines/ folders and 2,473 .shp files.
- Pinned: 97 shapefile sets (.shp + .shx + .prj) by key, size, ETag and LastModified; 454,595,012 bytes. Downloads use If-Match on the pinned ETag, and MD5 is checked for single-part ETags.
- License: USGS FAQ "What are the terms of use/licensing for map services and data from The National Map?": "Map services and data downloaded from The National Map are free and in the public domain. There are no restrictions". Attribution is requested, not required. A partner project XML (OR DOGAMI/OLC) adds no restriction.

## Shape and conversion

Each natural record is one delivered breakline shapefile: ESRI type 15 PolygonZ or type 13 PolyLineZ.

- The sample is the `Z[nPoints]` array of every record, in stored record and vertex order, copied unchanged as little-endian IEEE-754 float64.
- XY, the Z range, the M block (present in 43,161 of 44,519 emitted records), parts and .dbf attributes are dropped.

Selection rules:

- Shapefiles must be 0.5–15 MB, carry Z, and not be superseded copies or non-hydro layers.
- Metres only, judged from the .prj: a metre VERTCS, or a metre PROJCS when there is no VERTCS. A metre VERTCS paired with a foot PROJCS is rejected.
- Values must sit on the 0.001 lattice (written with at most 3 decimals).
- At most one file per subproject and two subprojects per project.

Missing-value and whole-file rules, shared by build and verify:

- Records that are all-zero, non-finite or ESRI no-data are excluded whole; more than 1% excluded vertices in a file is fatal.
- Whole files are skipped and listed for any of: placeholder zeros, fewer than 1,000 values, fewer than 20 distinct values, top value share ≥ 0.80, lattice share < 0.99, whole-metre share ≥ 0.5, or value runs < max(50, n/1000).

## Accepted output

- Pinned source files: 97 (79 projects; 72 PolygonZ, 25 PolyLineZ)
- Skipped whole files: 27
  - 14 regime (lattice share 0.087–0.9896)
  - 7 degenerate
  - 4 placeholder
  - 1 run-count
  - 1 whole-metre
- Primary samples: 70 (59 projects, 25 states; 49 PolygonZ, 21 PolyLineZ; 51 VERTCS-metre, 19 PROJCS-metre only)
- Primary values: 10,323,671
- Primary bytes: 82,589,368
- Sample size: minimum 16,895 values, median 95,916 (upper-middle 96,554), maximum 474,232
- Value range: -88.22 to 3,617.64 m
- Total value runs: 785,039; median eq-previous share 0.992
- Aggregate decoded SHA-256 (index order): `2207a7b5a921cfd74b6b18f92edc143f9264f20742c1287eddcf876ae97fe2ac`
- Strict v2: STRONG
  - best_bf 300.7 (top op `zl.divide_by_gcd`), production geomean 113.3, gap -19.28%
  - nearest neighbour HRSL population f64, fdist 0.690 / d_bf 0.202
  - no redundant series, sibling clones, fill or interleave warnings

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: ran it myself, success. It decodes independently via the .shx and the array module, re-checks the unit rule and every whole-file rule, and compares sha256 and manifest totals.
- Download validation: the driver has not re-run the download since the 100-file selection. I re-ran `breakline_z.py validate` offline for all 97 pinned rows with the current unit rule: 97/97 OK. The 3 dropped files remain on disk but are never read; re-running download.sh deletes them.
- Independent decode: my own stdlib `struct` walker over the .shp records reproduces all 70 samples byte for byte, including sha256 and value counts.
- Units: ranges fit each region in metres and would be impossible in feet. Examples: NM North Central minimum 1,234 m vs the state's 866 m low point; ID Southern 643–1,293 m; Utah Lake 1,366.9–1,397.4 m; Lake Champlain about 26–29 m. The cycle-2 judge checked all 71 files.
- Sub-regimes measured on the bytes:
  - 46 samples are cm-resolution (≥99% on 0.01) and about 15 are mm-resolution; some files mix both.
  - About 80% of values carry ESRI origin-offset round-off, e.g. `4.19999999999709` = fl(100004.2) − 100000. Only 20% are clean nearest-decimal doubles.
  - Both share one unit, scale and value lattice, so I judged them one family. The README's "sometimes with float round-off" understates the share; the numbers here are authoritative.
- Anomalies: VA Southampton/Henrico contains 3 vendor-blunder levels (-88.22 ×317, -19.69 ×365, -3.76 ×178 vertices). They are native values, kept.
- Near-duplicates: none. Same-project sibling pairs share at most 5.2% of values in identical long runs (MO-AR, boundary-straddling lakes).
- Novelty:
  - `novelty.py --terms` finds no breakline or hydro-flattening material locally, in the registry, ledger or downstream.
  - `--type/--instrument/--archive` return 0 members each.
  - `--url` crashed with "Invalid IPv6 URL", a tool bug caused by another manifest's URL. I replaced it with a grep for prd-tnm in `datasets/*/manifest.toml`: 4 recipes, none with breaklines.
- Rights: opened the USGS FAQ myself, plus one project XML use-constraint field. No credentials in any script.
