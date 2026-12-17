# 3DBAG v2025.09.03 CityJSON tile vertices (int32 mm quanta)

3DBAG (TU Delft 3D geoinformation group and 3DGI) is the nationwide
3D building model of the Netherlands. It is reconstructed by geoflow from
BAG footprints and AHN airborne lidar and published as about 8,900 quadtree
tiles of gzipped CityJSON 2.0. Each tile stores one shared
list of quantized integer vertices (`transform.scale = [0.001]*3`, so 1 unit
= 1 mm, plus a per-tile `transform.translate`). The LoD0, LoD1.2, LoD1.3 and
LoD2.2 geometries reference this list through integer `boundaries` indices.

This recipe emits the native integer vertex components, one sample per tile:

| series | source field | meaning |
|---|---|---|
| `vertex_z_mm_i32` | `vertices[i][2]` | height quanta; NAP height = v*0.001 + translate[2] |
| `vertex_x_mm_i32` | `vertices[i][0]` | easting quanta; RD New x = v*0.001 + translate[0] |

Northing (`vertices[i][1]`) is left out as a symmetric sibling of easting.
The `boundaries` topology (vertex indices) is also left out: it is an index
stream, close to existing mesh face-index families. The per-tile
`transform.translate` goes into `samples.jsonl` (`transform_translate`) and
`filtered/.../tile_stats.json` as metadata only.

## License

Per the release `metadata.json` `resourceConstraints`, the data are under
CC BY 4.0 (`http://creativecommons.org/licenses/by/4.0/`). Attribution:
"3DBAG door de 3D geoinformation onderzoeksgroep (TU Delft) en 3DGI".
`download.sh` downloads `metadata.json` and asserts that edition and license href.

## Selection

`tile_index.fgb` (FlatGeobuf, pinned SHA-256) lists 8,941 non-overlapping
leaf tiles at levels 3-10, with 64 km down to 500 m sides. Tile size adapts
to building density. Each entry carries `tile_id`, `cj_sha256` and
`cj_download`. A pure-stdlib FlatGeobuf reader in `scripts/bag3d.py` walks
the packed Hilbert R-tree leaves in order and takes 640 evenly spaced
entries, at index `(2i+1)*8941//1280`. Because the Hilbert order follows
space, this spreads the tiles evenly over the country. Levels in the
selection: 10:77, 9:281, 8:192, 7:85, 6:4, 5:1. All tiles are leaves, so no
area is covered twice. `sources.tsv` pins every tile's byte size, S3 ETag
MD5 and official SHA-256, 819,191,221 bytes in total. `check-index`
re-derives the selection from the local index on every run.

## Signal character (honest width notes)

- **Z is piecewise constant.** LoD0 footprint vertices sit at one level per
  tile (0 m NAP, about 11-26% of a tile's vertices). LoD1.2/1.3/2.2 vertices repeat
  each building's ground, eave and ridge heights in runs. The translate is
  about the mid-height of the tile extent, so values are symmetric around 0
  and per-tile max |z| equals half the tile's highest NAP height. In probe
  tiles: ±4,216 (one building), ±14,988 (coastal Holland), ±23,257 (Friesland),
  ±52,996 and ±102,506 (Limburg), ±72,409. **In the realized build, 565 of
  the 640 Z samples (88%) fit in int16.** The median per-tile max |z| is
  15,691 and the global range is ±102,506 (17-18 bits). So Z is mostly a
  16-bit signal in a native int32 container. The values are kept as the
  native int32, as published by CityJSON and FlatCityBuf, and are not
  re-offset. The build reports `tiles_fitting_int16` in `tile_stats.json`.
- **X** is the in-tile easting offset from the tile centre: about ±0.25-0.5 km
  (±250,000-516,000) at levels 9-10, and up to ±4 km (±4,024,793) at level
  6. Realized: the median per-tile max |x| is 522,851 (20 bits), 2 of the 640
  tiles fit in int16, and all fit in int24. Within a building the values are locally correlated.
  The vertex list holds about 3% exact duplicate vertices (LoD0 vs LoD1+), as
  published.
- Nearest local families are LAS point-cloud coordinates
  (`swisstopo_swisssurface3d_alps_las_z_i32`, `usgs_3dep_nc_geiger_laz_x_i32`).
  Those are dense scan streams. These samples are reconstructed polyhedral
  building vertices on a 1 mm lattice, in object order.

## Scripts

```bash
bash staging/tudelft_3dbag_v20250903_cityjson_vertex_mm_i32/download.sh  # ~819 MB
bash staging/tudelft_3dbag_v20250903_cityjson_vertex_mm_i32/build.sh
bash staging/tudelft_3dbag_v20250903_cityjson_vertex_mm_i32/verify.sh
```

- `download.sh` uses curl with `-C -`, `--speed-limit` and `--speed-time`
  and no `--max-time`. It does not use `--compressed`: the store serves the
  stored gzip with `Content-Encoding: gzip`, and the bytes must stay verbatim.
  It checks size, gzip magic, MD5 and SHA-256, then runs a full
  gzip/JSON/semantic validation (CityJSON 2.0, scale 0.001, metadata version
  v2025.09.03, EPSG:7415, all-int32 vertices).
- `build.sh` writes `samples/<id>/<series>/<L-X-Y>.bin`, `index/<id>/samples.jsonl`
  and `filtered/<id>/tile_stats.json`.
- `verify.sh` re-decodes each tile through a separate `struct.pack` path and
  compares bytes. It also checks the index fields, min/max and sha256, and that the
  dequantized coordinates lie within the tile's `geographicalExtent`. It rejects
  constant or duplicate samples, checks the manifest counts and sizes, and
  requires a median of at least 1,000 values per sample.

Realized output: 640 tiles, 34,569,453 vertices per series, 138,277,812
bytes per series (276,555,624 bytes in total, 1,280 samples). Values per
tile: median 46,411, min 68, max 143,300.
