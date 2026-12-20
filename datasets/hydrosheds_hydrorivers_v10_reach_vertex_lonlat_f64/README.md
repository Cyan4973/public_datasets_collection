# HydroSHEDS HydroRIVERS v1.0: river-reach vertex longitude and latitude (float64)

HydroRIVERS v1.0 (WWF / McGill University; Lehner & Grill 2013) is the global
vector river network derived from the 15 arc-second HydroSHEDS flow-direction
grid. It covers every river with a catchment of at least 10 km² or a mean flow
of at least 0.1 m³/s: 8,477,883 reaches between confluences, 35.9 million km.
It ships as one ESRI Shapefile per HydroSHEDS region.

This recipe decodes the PolyLine geometry of the nine regional shapefiles and
emits the vertex coordinates as two homogeneous float64 series:

| series | content | samples | values | bytes |
|---|---|---|---|---|
| `reach_vertex_lon_f64` | vertex X (longitude, deg WGS84) | 9 | 48,292,662 | 386,341,296 |
| `reach_vertex_lat_f64` | vertex Y (latitude, deg WGS84) | 9 | 48,292,662 | 386,341,296 |

One sample is one regional shapefile. Values come in stored record order and,
within a record, in stored point order (upstream to downstream). Value i of
the lon sample and value i of the lat sample belong to the same vertex.

Realized per region (2026-12-20 build; identical to the counts predicted from
the pinned `.shp`/`.shx` sizes, and re-derived by verify through the `.shx`):

| region | records | vertices |
|---|---|---|
| af Africa | 1,527,551 | 9,470,800 |
| ar North American Arctic | 324,078 | 1,849,947 |
| as Asia | 1,428,959 | 7,963,954 |
| au Australasia | 836,472 | 4,239,726 |
| eu Europe & Middle East | 938,544 | 6,187,997 |
| gr Greenland | 137,088 | 770,810 |
| na North & Central America | 986,463 | 5,996,906 |
| sa South America | 1,620,963 | 7,597,099 |
| si Siberia | 677,765 | 4,215,423 |

## Why this is interesting material

- The coordinates are vectorised from a raster. Every vertex sits on the
  1/480-degree lattice within about 6e-10 degrees (a GIS low-bit residue, so
  values are not exact k/480, and essentially none is float32-exact).
  Interior vertices are 15″ cell centres (k+0.5)/240. Reach end points
  (confluences and outlets) are often cell edges k/240: 5-10 % of all
  vertices are edges, depending on the region.
- Inside a reach, consecutive vertices step by 0, ±1 or ±2 cells (D8 moves,
  simplified). At record boundaries the stream jumps to the next reach.
  Records interleave basins, so these jumps are not monotone.
- Probe statistics (gr full file): lon has 22,734 distinct lattice values,
  zlib 3.9x, xz 7.5x; lat has 11,121, zlib 7.8x, xz 11.6x. In af/au prefixes,
  lon gives zlib 3.2-4.7x and lat 9.7-10.4x. Lon and lat are statistically
  different streams (the latitude span per region is narrower).

## Natural record choice

A single reach (about 5.7 vertices on average) is an edge of a connected
network, not an independent record. 96.5 % of reaches end exactly at the
first vertex of another reach (measured on the gr prefix). Basins (`MAIN_RIV`)
are not contiguous in the file: 1,699 basins appear in 12,980 runs in the
first 49,526 gr records, and the median basin has one reach. Regrouping them
would reorder the producer's data and still leave most samples tiny. The
producer distributes and documents HydroRIVERS per region, as one PolyLine
layer per region, the same unit the accepted HydroSHEDS DIR/ACC recipes use
for their rasters. So one regional shapefile = one sample. Nine samples is
the whole natural population; the global zip only duplicates it and is not
used.

## Decode

Pure standard library (`scripts/hydrorivers.py`):

1. `zipfile` inflates `HydroRIVERS_v10_<r>_shp/HydroRIVERS_v10_<r>.shp`
   (CRC32 checked).
2. Main header: file code 9994 (big-endian), file length = member size,
   version 1000, shape type 3 (PolyLine), and the region bbox (little-endian).
3. Each record: big-endian record number (must be sequential) and content
   length. Then little-endian shape type (must be 3; null shapes are fatal),
   record bbox, NumParts (≥ 1), NumPoints (≥ 1), part starts (0 first,
   strictly increasing), and NumPoints `<dd` pairs. The content length must
   equal 44 + 4·NumParts + 16·NumPoints.
4. Multi-part records: the parts' points are contiguous in the record, so
   they are concatenated in stored order. Their count goes to the index. The
   2026-12-20 build found none in any region (multipart=0 everywhere), and no
   record has a single point.
5. X values go to the lon stream and Y values to the lat stream, each written
   as raw little-endian float64.

Checks in both build and verify: every value finite, inside the file header
bbox (1e-9° tolerance) and within 1e-8° of the k/480 lattice; every record's
vertices inside its record bbox (build); at least 1,000 distinct lattice
values per stream; no value filling ≥ 80 %; X ≠ Y. The verifier
(`scripts/verify_hydrorivers.py`) does not import the builder. It walks the
`.shp` through the `.shx` offsets, requires `.shx` count = `.dbf` count,
de-interleaves by array slicing, compares bytes with every sample, and checks
the index rows and the manifest totals. Both scripts run self-tests on
synthetic shapefiles first, covering multi-part records, cell-edge vertices
and the rejection cases.

## Download

`download.sh` fetches nine zips and the HydroSHEDS TechDoc v1.4 PDF (license
evidence), 555,600,040 bytes in total. It uses resumable curl (`-C -`,
stall-based `--speed-limit/--speed-time`, no `--max-time`) and checks each
file before renaming it into place:

- exact size;
- Backblaze `x-bz-content-sha1` (the af object has none, being a large-file
  upload);
- sha256 (pinned for all ten files, from the 2026-12-20 download);
- for zips, `check-zip`: exact member list with pinned method, size and CRC32
  (`scripts/pins.json`), a full CRC test, the WGS84 `.prj`, the shp header,
  and `.shx` count = `.dbf` count.

## License and attribution

The HydroRIVERS product page says: "The HydroRIVERS database is freely
available for scientific, educational and commercial use. The data are
distributed under the same license agreement as the HydroSHEDS core products,
which is included in the HydroSHEDS Technical Documentation. … By downloading
and using the data the user agrees to the terms and conditions of this
license." The agreement is the HydroSHEDS version 1 License Agreement (WWF),
Appendix A of TechDoc v1.4. It is the same license already accepted for
`hydrosheds_v1_flow_direction_30s_u8` and
`hydrosheds_v1_flow_accumulation_30s_u32`. It is a custom license, not CC:

- §2.1.1 allows use and reproduction to integrate the data into derivative
  works.
- §2.1.2 allows distribution only inside derivative works and states that the
  Licensed Materials may not be licensed or distributed as a stand-alone
  product. This repository stores only the recipe. **Stand-alone
  redistribution of the decoded coordinate streams is not allowed.**
- Exhibit B requires this attribution statement:

> This product [insert Licensee Derivative Product name] incorporates data
> from the HydroSHEDS version 1 database which is © World Wildlife Fund, Inc.
> (2006-2022) and has been used herein under license. WWF has not evaluated
> the data as altered and incorporated within [insert Licensee Derivative
> Product name], and therefore gives no warranty regarding its accuracy,
> completeness, currency or suitability for any particular purpose. Portions
> of the HydroSHEDS v1 database incorporate data which are the intellectual
> property rights of © USGS (2006-2008), NASA (2000-2005), ESRI (1992-1998),
> CIAT (2004-2006), UNEP-WCMC (1993), WWF (2004), Commonwealth of Australia
> (2007), and Her Royal Majesty and the British Crown and are used under
> license.

Citation: Lehner, B., Grill G. (2013). Global river hydrography and network
routing: baseline data and new approaches to study the world's large river
systems. *Hydrological Processes*, 27(15): 2171-2186.
https://doi.org/10.1002/hyp.9740. Data available at https://www.hydrosheds.org.

## Novelty and caveats

- Nearest local family: `natural_earth_10m_geometry_xy_f64`, which holds
  hand-generalised cartographic polygons and polylines stored as interleaved
  XY, one sample per feature. HydroRIVERS is raster-derived and lattice-snapped
  with low-bit residue, and it is de-interleaved here. Downstream neighbours:
  `gtfs_shapes_lat_lon_f64`, Movebank, NOAA CSB lon/lat. The Strict v2 gate
  decides.
- The same host already serves the two raster HydroSHEDS recipes (DIR u8,
  ACC u32). They use different files and different quantities.
- The total primary payload of about 773 MB is under the 1 GB cap but well
  above the ~100 MB downstream sub-sample. If one axis turns out to be a
  sibling clone, keep lon and drop lat.
- The candidate card claimed every vertex is at (k+0.5)/240. Probing showed
  reach end points are often on cell edges, so the lattice check uses k/480.
