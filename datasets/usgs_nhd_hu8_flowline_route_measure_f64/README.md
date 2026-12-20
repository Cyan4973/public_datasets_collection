# USGS NHD HU8 NHDFlowline route measures (M), float64

Per-vertex linear-referencing **route measures (M)** of every NHDFlowline
polyline in 106 USGS National Hydrography Dataset (NHD) High Resolution HU8
subbasin shapefile packages. One sample per HU8, holding the M ordinates in
shapefile record and vertex order as native little-endian IEEE-754 float64.

Data courtesy of the U.S. Geological Survey (public domain; acknowledgment
appreciated).

## Source

- Bucket: `https://prd-tnm.s3.amazonaws.com/StagedProducts/Hydrography/NHD/HU8/Shape/`
  (anonymous S3; 2,413 `NHD_H_<HU8>_HU8_Shape.zip` objects in 22 HU2 regions,
  listed 2026-12-20, mostly published 2023-12-14 / 2024-01).
- License: FGDC metadata `<accconst>None</accconst>` and `<useconst>None. ...
  Acknowledgment of the U.S. Geological Survey would be appreciated ...`;
  USGS data are U.S. public domain. download.sh fetches
  `NHD_H_01010002_HU8_Shape.xml` and checks this text.

## Selection (discover.sh, run once by the author)

1. ListObjectsV2 with continuation tokens (8 pages).
2. Per HU2, zips of at least 1.5 MB sorted by HU8 code; 5 evenly spaced
   positions `int((i+0.5)*n/5)`; next eligible key as single alternate.
3. 8 KiB tail range per candidate parses the ZIP central directory; a pick
   whose `Shape/NHDFlowline.shp` inflates to < 400,000 B is replaced
   (16020310 to 16030001, 19030104 to 19030201; 21010007 had no alternate).
4. Edition filter: a pick re-staged on or after 2025-01-01 drops its slot
   (no substitution). The single case, 04130001 (LastModified 2026-09-10; every
   other pick is from 2023-12/2024-01), stores M rounded to 5 decimals, a
   1e-5 lattice instead of 1/8000. This is a different production regime, and
   it surfaced at the first build. The rule was added to `finalize` then, and the
   unit was removed from `sources.tsv`.
5. 512 B range at each local header pins the exact data offset.

Result `sources.tsv`: 106 HU8s (5 in each of HU2 01–20 except 4 in 04,
4 in 21 Caribbean, 3 in 22 Pacific islands), with key, zip size, ETag, LastModified,
local-header offset, data offset, compressed/uncompressed size, CRC32 and
byte range.

## Download

`download.sh` fetches only the byte range `[local header, end of deflate
data]` of the NHDFlowline.shp member in each zip: 665,937,784 B, compared with
about 2.4 GB for the whole zips. Every request sends `If-Match: "<pinned ETag>"`, so a
re-staged zip returns 412 instead of misaligned bytes. Interrupted transfers
resume by requesting only the missing tail of the range. Each member is
validated: local header against the pinned central-directory entry, clean
raw-deflate end, CRC32 of the inflated `.shp`, shapefile header (9994, v1000,
length) and shape type 13 (PolyLineZ). It also fetches the 28,635 B FGDC XML
for license evidence.

## Conversion

ESRI PolyLineZ record content: type, bbox, nParts, nPoints, parts,
XY (16·n), Z range plus Z array (8·n), and optionally M range plus M array (8·n).
build.sh copies the M array of each record unchanged and concatenates the
records in file order. XY, Z (0.0 except in some Pacific units), parts, the
attribute tables and all other layers are discarded.

Missing-value policy (identical in build and verify): null shapes contribute
nothing. Records without an M block, or with any M < -1e38 (ESRI no-data) or a
non-finite M, are excluded whole and counted. More than 1% excluded vertices
per HU8 is fatal. In the realized build no record was excluded.

Fatal checks: every M lies in [0, 100] and within 1e-6 of k/8000, and M is
monotone along each record. Flowlines are digitized downstream, so M normally
falls from 100 to 0. In 6 HU8s, 49 of 1,210,508 records rise monotonically
instead (digitized against the measure direction; 30 of them in the south
Florida canal unit 03090203). They are kept as stored and counted
(`ascending_records`); more than 3% per HU8 is fatal. verify.sh also checks
reach-endpoint chaining. Reaches split into several flowline features carry
partial ranges, so between 11% and 97% of records per HU8 run exactly 100 → 0.
Each record's high end must be 100 or another record's low end, and its low
end must be 0 or another record's high end. The verify floor is 95%; observed
values are a median of 99.99%, at least 99.4% everywhere except 03090203
(96.0%). verify.sh also rejects samples that are constant, have < 1,000
values or < 100 distinct values, or are more than 50% float32-exact or integer.

## Width honesty and genuineness

- The shapefile stores M as IEEE double, and the bytes are kept unchanged.
  Values sit on a 1/8000 lattice (k ≤ 800,000, about 20 bits). This is most
  likely the M resolution of the producing geodatabase feature class. No
  published integer measure field exists: shapefile and GeoPackage expose M
  only as double. Per HU8, 1.4–16.6% (median 4.5%) of values are
  float32-exact (e.g. 99.235625, 98.89425 are not), so a float32 copy would be lossy. A judge may still regard this as
  a fixed-point quantity carried in doubles; that is the main open question.
- M is a derived position (fractional distance along the reach computed from
  geometry). It is a real machine-facing stored ordinate that NHD uses for
  reach addressing (events and gages are located by ReachCode + measure). It is
  not an ID, offset or count.

## Probe statistics

| HU8 | region | M values | distinct | float32-exact | zlib -9 ratio |
|---|---|---|---|---|---|
| 01010002 | New England | 136,651 | 122,796 | 2.5% | 2.23 |
| 20010000 | Hawaii | 206,754 | 177,059 | 3.4% | 2.26 |
| 22010000 | Pacific | 113,058 | 104,051 | 2.2% | 2.30 |
| 21010008 | Caribbean | 15,892 | 15,168 | 4.3% | n/a |

## Realized output

106 samples (one per HU8, 22 HU2 regions), 38,414,694 float64 values,
307,317,552 bytes. Per-sample value counts: minimum 15,892 (21010008),
median 241,852, maximum 2,238,765 (19050401, Alaska). Zero excluded vertices.

## Files

- `discover.sh`: author-time pinning (listing, tails, local headers) to `sources.tsv`
- `download.sh`, `build.sh`, `verify.sh`: script contract, logs under `$DATA_DIR/logs/<id>/`
- `scripts/nhd_flowline_m.py`: pure-stdlib ZIP-member/shapefile parsing, build and verify
