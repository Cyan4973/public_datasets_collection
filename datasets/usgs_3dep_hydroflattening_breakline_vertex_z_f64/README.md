# USGS 3DEP hydro-flattening breakline vertex Z (metres), float64

The per-vertex **elevation Z** of every 3-D hydro-flattening breakline
(PolygonZ / PolyLineZ shapefile) that 3DEP lidar vendors delivered with their
projects. These are the water-surface heights used to flatten lakes, ponds and
double-line rivers in the bare-earth DEM: constant along a flattened
waterbody, and stepping downstream along river banks. Each sample is one
delivered breakline shapefile. It holds the `Z[nPoints]` arrays of all its
records, concatenated in stored record order, as native little-endian
IEEE-754 float64 in metres (NAVD88 or the project's orthometric datum).

Data courtesy of the U.S. Geological Survey, National Geospatial Program. The
data are public domain.

## Source

- Bucket: `https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/metadata/`
  (The National Map staged products, anonymous S3). Each 3DEP project has
  `<project>/<subproject>/breaklines/` folders with the vendor's breakline
  deliverable. Most hold a FileGDB, some a GeoPackage, and some ESRI
  shapefiles.
- License: USGS FAQ "What are the terms of use/licensing for map services and
  data from The National Map?" states: *"Map services and data downloaded from
  The National Map are free and in the public domain. There are no
  restrictions; however, we request that the following acknowledgment
  statement ... 'Map services and data available from U.S. Geological Survey,
  National Geospatial Program.'"*
  (https://www.usgs.gov/faqs/what-are-terms-uselicensing-map-services-and-data-national-map).
  The AWS Open Data registry entry `usgs-lidar` also lists "US Government
  Public Domain".

## Selection (`discover.sh`, run once by the author on 2026-12-23)

1. ListObjectsV2 with delimiter: 735 projects, 3,708 subproject prefixes and
   2,141 `breaklines/` folders. A full listing of those folders gives 157,828
   keys, including 2,473 `.shp` files.
2. Key and size filter (`breakline_z.py candidates`):
   - Drop superseded copies, matched by path segments under `breaklines/`
     (`old`, `original`, `pilot`, `backup`, `copy`, ...; 419 files).
   - Drop non-hydro layers (bridge, culvert, structure, soft, dam, bathymetric;
     342 files).
   - Keep files of 0.5–15 MB that have sibling `.shx` and `.prj` files.
   - Drop byte-identical duplicates by (size, ETag).
   - Result: 941 candidates.
3. Header and `.prj` probe (100-byte range plus the `.prj`):
   - Shape type must be 13 (PolyLineZ) or 15 (PolygonZ). 122 2-D polygon
     files (type 5) and one type 25 were dropped.
   - The header Z range must not touch zero (placeholder Z) and must stay
     inside [-100, 4500] m. A header Z box left at -DBL_MAX passes to the
     record probe.
   - **Metres only.** The vertical unit is the `UNIT` inside the `.prj` `VERTCS`.
     When there is no `VERTCS`, the linear unit of the `PROJCS` is used, and it
     must be Meter. US-survey-foot and international-foot projects (314 files)
     and files with no metre evidence (51) are excluded. They are not
     converted.
   - **Foot-PROJCS rule** (added in repair, `unit_decision()`): a `Meter` `VERTCS`
     paired with a `PROJCS` whose linear unit contains "foot"/"feet"
     (`Foot_US`, `Foot`, `Foot_International`, ...) is rejected as
     `vertcs_metre_projcs_foot_inconsistent`. All three pinned files with that
     pairing hold feet values. IL_BondCo_2015 `Hydro_Polygons` has Z 407–627,
     while Bond County IL water is about 124–191 m and the Illinois high point
     is 376 m; the vendor Hydro XML says `altunits=feet`.
     IL_WestCentral_2017 `lakes` has Z 425–697. FL_PeaceRiver_2014 lake
     breaklines have p99 116, which is 35 m if read as feet and fits the
     basin. These 3 rows were removed from the 2026-12-23 selection, and no
     replacements were drawn (`discover.sh` was not re-run).
4. Record probe on the first 64 KiB (complete records only). Each probed Z
   value is classified as on the **0.001 lattice** when
   `|z - round(z, 3)| <= 1e-9`. That covers vendor values written with at most
   3 decimals, including those that carry float round-off such as
   `108.82000000000001` or `39.771999999997206`. Values off the lattice are
   full-precision interpolated or unit-converted doubles (e.g.
   `420.97008941667445`, a 2-decimal foot value converted to metres).
5. For lattice survivors and files whose first record exceeds 64 KiB, the
   probe also fetches the `.shx` index plus four 32 KiB windows that start at
   record boundaries near 25/50/75/100% of the file. Regime split of the
   343 classifiable metre candidates: **lattice 150** (44%), mixed (1–99% on
   the lattice) 137, full precision 56. Another 20 files could not be
   classified (every probed record larger than the window) and 5 had
   all-zero records.
6. **Regime choice:** only the lattice regime is kept. It is the largest single regime, though not a majority. Mixed and full-precision files are not combined with it, which keeps
   one tick-lattice regime per family (`regime.txt` = `lattice`). Then one file
   per subproject (the largest) and at most two subprojects per project
   (evenly spaced in name order).

Result `sources.tsv`: 97 shapefiles from 79 projects (72 PolygonZ, 25
PolyLineZ). It is the 100-file selection minus the 3 files that fail the
foot-PROJCS rule. 66 declare a metre `VERTCS` with a metre `PROJCS`; 31 have no
`VERTCS` and a metre `PROJCS`. Their Z ranges match metres, e.g. Utah Lake 1366.9–1397.4 and MO/AR
Mississippi floodplain 57–143. The table pins key, size, ETag, LastModified,
`.shx`/`.prj` size and ETag, shape type, header Z range, units and probe
statistics. Download total: 454,595,012 bytes.

## Download

`download.sh` fetches `.shp`, `.shx` and `.prj` for each pinned source with
resumable curl and `If-Match` on the pinned ETag. It verifies the MD5 when the
ETag is single-part, then validates each set:
- magic 9994, version 1000, header length equal to file size, and the pinned
  shape type
- a full record walk, with each content length matching either the no-M or
  the with-M layout
- a `.shx` record count equal to the `.shp` record count
- the `.prj` metre rule (including the foot-PROJCS rejection), which must
  reproduce the pinned `unit_basis`

## Conversion (`build.sh`)

ESRI PolyLineZ/PolygonZ record content is: type, box, nParts, nPoints,
parts, XY (16·n), Zmin/Zmax, Z (8·n), then optionally Mmin/Mmax and M (8·n).
The record header is big-endian and the content little-endian. The content
length (in 16-bit words) shows whether the M block is present, and that block
is skipped. Only `Z[nPoints]` is copied, unchanged, record after record in
file order. XY, M, the Z range, parts and the attribute table are discarded.

Missing-value policy, shared by build and verify:
- Null-shape records contribute nothing.
- Records with any non-finite Z or any Z < -1e38 (ESRI no-data) are excluded
  whole and counted.
- Records whose Z are all exactly 0.0 are placeholders. They are excluded
  whole and counted.
- If more than 1% of a file's vertices are excluded, the build fails.
- Exact 0.0 vertices mixed into an otherwise valid record are placeholders when
  0.0 lies more than 1 m outside the range of that record's non-zero Z (e.g. a
  lake ring at 1165.813 m with eight 0.0 vertices). Such a record is not
  repaired. The whole file is skipped instead (see below). Zeros inside a
  near-sea-level record (tidal and coastal lines around 0 m) are genuine values
  and are kept.
- No imputation.

Whole-file rule, shared by build (skip) and verify (re-check): a shapefile
is not emitted when its full Z stream fails any of the following. Skipped
files are listed in
`filtered/<id>/skipped_degenerate.tsv` with the reason:
- the placeholder rule: any record containing placeholder 0.0 vertices (above)
- the degeneracy rule: fewer than 1,000 values, fewer than 20 distinct
  values, or one value making up 80% or more of the stream. Small files
  holding a few big lakes fail this.
- the full-file number regime: the 0.001-lattice share must be at least 0.99.
  The selection probes saw only part of each file.
- the whole-metre tick rule: a file is skipped when half or more of its values
  are whole-metre doubles (`z == floor(z)`). Integer-only values sit on a
  different tick lattice and bit pattern from the cm/mm decimal regime.
- the run-count rule: with `runs = 1 + #{i : z[i] != z[i-1]}`, a file is
  skipped when `runs < max(50, n / 1000)`. Such a file is a handful of
  constant levels repeated over a very long stream.

## Verify (`verify.sh`)

An independent decode path: record offsets come from the `.shx` index rather
than the sequential `.shp` walk, and Z is decoded with the `array` module.
Verify compares each sample byte for byte, checks that every skipped file
really fails the whole-file rule and every emitted file passes it, and
re-checks:
- the per-file `.prj` unit rule (including the foot-PROJCS rejection), logged
  per file
- the value range [-100, 4500] m
- the lattice regime (at least 99% of values on the 0.001 lattice)
- whole-metre share below 0.5 and value runs at least `max(50, n / 1000)`
- fill and size: top value share below 80%, at least 20 distinct values, at
  least 1,000 values
- index fields, min/max, sha256, duplicates, and manifest totals

## Realized output (build of 2026-12-23)

**70 samples from 59 projects. 10,323,671 values. 82,589,368 bytes.** Median
96,554 values per sample (upper-middle value as the build reports it; the gate's
mean-of-two-middle median is 95,916). 49 PolygonZ and 21 PolyLineZ files. 51
declare a metre `VERTCS`; 19 rely on a metre `PROJCS` with no `VERTCS`. 27 of
the 97 pinned files were skipped:
- 14 for the full-file regime (mixed, lattice share 0.09–0.9896). The
  selection probes saw only part of each file.
- 7 for degeneracy: four tidal/coast files with 2–8 distinct values, two lake
  files with 10 and 18 distinct values, and AZ Yavapai with a top value share
  of 0.85.
- 4 for placeholder zeros: NE Hat Creek (4 records), Eastern Vermont Lot6 (2),
  LA Sabine River (1, a 13.8–19.6 m river record with 19 zero vertices) and
  TX Neches Basin (1).
- 1 for the run-count rule: VA Norfolk 2013 Tidal_Waters (36 value runs and
  29 distinct tidal levels in 452,685 values; the threshold is 453 runs).
- 1 for the whole-metre tick rule: NM Northeast B2 2018 lakes (integer share
  1.0000).

Per-sample eq-previous share: median 0.992, range 0.348–0.99866. Highest
whole-metre share among emitted samples: 0.1997 (FEMA R6 OK Craig/Nowata
river); fewest value runs: 61 (VA West Chesapeake B2, 22,493 values). The highest
top value share among emitted samples is 0.794, just under the 0.80 cut.

## Character of the material

The stream is run-dominated: constant runs over a lake outline, with steps
between waterbodies and along rivers. Probes show 93–99.5% of values equal
to the previous value, hundreds to thousands of distinct values per file, and
zlib ratios of 25–180x.

Strict v2 (`tools/autocollect/strict_v2.py gate`, re-run on the 70-sample
build of 2026-12-23): verdict **STRONG**. No redundant series, no sibling
clones, no fill or interleave warnings, mode share 0.230. Best depth-3
bruteforce ratio is 300.7 (top op `zl.divide_by_gcd`, which reflects the 0.001
lattice). The production geomean is 113.3, a gap of -19.28%. Nearest
neighbours by feature distance:
- HRSL population f64 (local): fdist 0.690, d_bf 0.202
- HRSL population f64 (tr_ood): fdist 0.716, d_bf 0.087
- UCI household power global intensity: fdist 0.720
- UCI appliances T9: fdist 0.727
- NOAA CO-OPS water temperature f64: fdist 0.728
- NDBC wave height (tr_train): fdist 0.743, d_bf 2.27

All are far above the 0.15 clone threshold. The NAIF piecewise-constant SPK
family is not among the ten nearest.
