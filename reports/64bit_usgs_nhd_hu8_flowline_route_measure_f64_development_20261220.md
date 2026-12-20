# USGS NHD HU8 NHDFlowline route measure (M) float64 development

## Outcome

Accepted `usgs_nhd_hu8_flowline_route_measure_f64`. Each sample holds the per-vertex linear-referencing route measures (M) of every NHDFlowline polyline in one USGS National Hydrography Dataset High Resolution HU8 subbasin, as native little-endian IEEE-754 float64.

This is the first linear-referencing measure quantity in the corpus at any width. Nearby families are vector-geometry coordinates (`natural_earth_10m_geometry_xy_f64`, `hydrosheds_hydrorivers_v10_reach_vertex_lonlat_f64`), and they carry XY or lon/lat, not measures. Strict v2 measured STRONG: nearest family fdist 0.6136, production gap -31.59%.

## Source and rights

- Source: USGS The National Map staged products, anonymous S3 bucket `prd-tnm`, `StagedProducts/Hydrography/NHD/HU8/Shape/NHD_H_<HU8>_HU8_Shape.zip`. The bucket listing on 2026-12-20 had 2,413 zips in 22 HU2 regions.
- Edition: all 106 pinned zips have LastModified 2023-12-14..2024-01-05 (95 from 2023-12, 11 from 2024-01). Each is pinned by key, size, ETag, member CRC32 and byte range in `sources.tsv`.
- License: U.S. Government public domain (USGS-produced data). The pinned FGDC metadata `NHD_H_01010002_HU8_Shape.xml` (28,635 B, MD5 `e11a3a23f1cead4b625bd46241246062`) has origin "U.S. Geological Survey, National Geospatial Program", `<accconst>None</accconst>` and `<useconst>None ... Acknowledgment of the U.S. Geological Survey would be appreciated for products derived from these data.</useconst>`. The README acknowledges USGS.

## Shape and conversion

- Natural record: the NHDFlowline feature class of one HU8 subbasin, a hydrologically connected reach network. The sample is the concatenation of every record's M array in shapefile record and vertex order. This follows the accepted vector-geometry precedents.
- Selection: per HU2, zips of at least 1.5 MB sorted by HU8 code, 5 evenly spaced picks. A pick whose NHDFlowline.shp inflates to less than 400 kB is replaced by the next key (16020310 and 19030104 were replaced; 21010007 had no alternate). Picks re-staged on or after 2025-01-01 are dropped without substitution. The single case was 04130001 (2026-09-10), which uses a 1e-5 lattice.
- Download: HTTP byte ranges with If-Match fetch only the `Shape/NHDFlowline.shp` local ZIP members: 665,937,784 B, of 1,880,530,221 B of whole zips. Each member is validated (local header against the central directory, clean raw-deflate termination, CRC32, shapefile code 9994, version 1000, shape type 13).
- Conversion: raw-inflate, walk the PolyLineZ records, copy the nPoints M doubles unchanged. XY, Z, the M-range headers, parts and attributes are dropped.
- Missing-value policy (build and verify): null shapes contribute nothing. Records without an M block, or with M < -1e38 or non-finite, are excluded whole; more than 1% excluded vertices is fatal. Values that are off-range, off-lattice or not monotone within a record are fatal. Ascending records are kept; more than 3% per HU8 is fatal. Realized: 0 excluded vertices, and 49 of 1,210,508 records ascending (at most 1.18% in one HU8).
- Width: M sits on a 1/8000 lattice (k ≤ 800,000) but is published only as IEEE double. Per HU8, 1.4–16.6% (median 4.5%) of values are float32-exact, so a float32 copy would be lossy, and an integer k would be a local remap. Float64 is the native public width, as in the accepted GRAV-D 0.01 mGal, HamSCI 1 mHz and EOT20 lattice-in-double families.

## Accepted output

- Primary samples: 106 (5 in each of HU2 01–20 except 4 in 04; 4 in 21; 3 in 22)
- Primary values: 38,414,694
- Primary bytes: 307,317,552
- Minimum sample: 15,892 values (21010008)
- Median sample: 241,852 values (upper middle; gate reports 240,397.5)
- Maximum sample: 2,238,765 values (19050401, Alaska)
- Records kept: 1,210,508; excluded vertices: 0; ascending records: 49
- Minimum reach-endpoint chaining fraction: 0.9602 (03090203, south Florida canals); floor 0.95
- Aggregate SHA-256 of the samples in index order: `1609d2a853674149061075e12d80ffb8e06329cecbf80ba7ac444b1c2e4faeb9`

## Judge checks

- `python3 tools/autocollect/gate.py staging/usgs_nhd_hu8_flowline_route_measure_f64`: PASS, no warnings.
- `bash staging/usgs_nhd_hu8_flowline_route_measure_f64/verify.sh`: `verify_ok samples=106 values=38414694 bytes=307317552 median_values=241852 regions=22 min_chained_fraction=0.9602`.
- build.sh, verify.sh and the parser make no network calls. The only token in the scripts is the S3 continuation token. `__pycache__` is gitignored.
- Independent decode: my own `/tmp` parser re-inflated the members of 01010007, 03090203, 20010000, 22030001, 19050401 and 17010213.
  - The concatenated M arrays matched the samples byte for byte, and the index sha256 values matched.
  - The M-range header of every record equalled the min/max of its M array.
  - File bboxes fall in the expected regions. Alaska Z values go up to 2,150 m while the sample stays in [0,100], which confirms M is extracted and not Z.
- Byte statistics on 8 samples, plus per-sample stats on all 106:
  - Every value equals round(v·8000)/8000 exactly and lies in [0,100].
  - Steps fall 96–99% of the time, with resets at record boundaries. Equal steps: median 0.003%.
  - Endpoint (0/100) share: median 3.7%, max 15.9%. No fill.
  - Distinct fraction: median 0.82.
  - Only about 2–6% of values have their 24 low mantissa bits zero, so the values are not hollow.
  - Differences between samples follow vertex density; the lattice, unit and generator are the same everywhere.
- Rights: I read the pinned XML, and fetched the FGDC XMLs for 19050401, 22030001 and 03090203. All show identical `accconst`/`useconst` None.
- Novelty: `novelty.py` crashes on a malformed URL in another recipe, so I ran it through a `/tmp` wrapper that tolerates it.
  - The only matches are same-host USGS 3DEP LAZ recipes (a different product) and the NWM streamflow recipe on the term 'nhd'.
  - There are no registry or downstream matches.
  - `--type`/`--instrument`/`--archive` give 0 collisions.
  - The vocabulary has no measure or linear-referencing type.
- Minor issue: the `download.sh` header comment still says "107" zips, but the code expects 106. This is cosmetic.
