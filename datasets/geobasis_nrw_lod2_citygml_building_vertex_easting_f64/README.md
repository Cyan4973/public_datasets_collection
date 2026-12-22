# Geobasis NRW LoD2 CityGML building vertex eastings (float64)

North Rhine-Westphalia (Germany) publishes its state-wide LoD2 3D building
model as 35,022 CityGML 1.0 tiles of 1 km x 1 km each (Geobasis NRW,
Bezirksregierung Köln; ALKIS footprints plus roof shapes reconstructed from
airborne lidar; AdV CityGML LoD2 profile). Every building is a set of
planar boundary surfaces (WallSurface, RoofSurface, GroundSurface). Each
surface is a `gml:Polygon` whose `gml:LinearRing` stores its vertices as
decimal text in a `gml:posList srsDimension="3"` (`E N H E N H ...`). The
CRS is `urn:adv:crs:ETRS89_UTM32*DE_DHHN2016_NH` (ETRS89 / UTM 32N + DHHN2016
heights), published to 1 mm.

This recipe emits **one series**: the easting of every ring vertex, one
sample per tile, as float64.

| series | source field | meaning |
|---|---|---|
| `vertex_easting_f64` | tokens 0, 3, 6, ... of each kept `gml:posList` | UTM32 easting, metres (about 280,000-540,000 m, 3 decimals) |

Northing and height are not emitted. Northing is a symmetric sibling of
easting. Height is covered at 32 bits by the 3DBAG family (below).

## License

`Lizenzbedingungen Geobasis NRW` (PDF linked from the 3D-Gebäudemodelle
product page, Stand 3/2020, sha256 `313f49bd...5549dce`): "Es gelten die
durch den IT-Planungsrat im Datenportal für Deutschland (GovData)
veröffentlichten einheitlichen Lizenzbedingungen „Datenlizenz Deutschland –
Zero“ (https://www.govdata.de/dl-de/zero-2-0). Jede Nutzung ist ohne
Einschränkungen oder Bedingungen zulässig." The license is dl-de/zero-2-0, with
no conditions.

## Relation to existing families (novelty, stated plainly)

- **Related material: `tudelft_3dbag_v20250903_cityjson_vertex_mm_i32`**
  (accepted, 32-bit). That family holds Dutch 3DBAG LoD2 building vertices as
  CityJSON *quantized int32 millimetre offsets* from a per-tile translate.
  It has the same kind of object (lidar-reconstructed LoD2 building
  geometry) but comes from another producer, encoding and width. This
  recipe is the native-decimal float64 counterpart: absolute projected
  eastings, written as decimal text by the producer and parsed straight to
  binary64, with no shared vertex list. In CityGML every ring re-states its
  vertices, so each corner appears in several wall, roof and ground rings,
  plus the repeated closing vertex. This is "new source / new
  representation of a known modality", not an unrelated modality.
- Other nearby families are CAD B-rep points (`nyu_abc_cad_step_cartesian_point_xyz_f64`,
  model units), building footprints as f32 / i16 (Google Open Buildings,
  Protomaps OSM tiles), and GIS lon/lat vector families.

## Selection (pinned) and its bias

`index.json` (live listing, fetched 2026-12-21) lists 35,022 tiles,
219.6 GB, all timestamped 2026-05-26. The selection keeps tiles of at least
1,000,000 bytes (21,392), sorts them by name, and takes every 100th starting
with the first. That gives **214 tiles, 2,236,469,123 bytes**, from 1.52 MB
to 67.5 MB. `sources.tsv` pins name, size, timestamp, Apache ETag
(size+mtime, not a content hash), sha256 and URL. `discover.sh` re-derives
the list from a fresh listing. Because names are `LoD2_32_<E km>_<N km>`,
sorting by name walks west to east, so the stride spreads tiles across the
state.

**Selection bias:** the 1 MB threshold drops rural and sparsely built tiles,
including the 2,376 empty 1,553-byte header-only tiles. Rural villages and
open land are under-represented, and towns and cities are over-represented.
This is deliberate, so that the bounded download carries dense material. It
is not a uniform sample of the state.

sha256 values: the provider publishes no content hashes. When this recipe
was authored, only the two tiles fetched during probing
(`LoD2_32_280_5657`, `LoD2_32_382_5701`) had pinned sha256 values. The
first full download (2026-12-21) recorded every tile's hash in
`downloads/<id>/tile_sha256.tsv`. Those values matched both probe pins and
are now copied into `sources.tsv`, so all 214 tiles are hash-pinned, and
`download.sh`, `build.sh` and `verify.sh` enforce them.

## Republication

The tiles carry 2026-05 timestamps, and Geobasis NRW republishes the model
periodically. `download.sh` first re-fetches `index.json`. If any pinned
tile's size or timestamp changed, or a tile is no longer listed, it stops
with a `REPUBLISHED ... re-run discover.sh` message. Per-tile size and
sha256 mismatches also fail, with an explicit republication message. The
recipe never silently switches to a different release.

## Parsing and exactly what is kept

`scripts/nrw_lod2.py build` streams each tile with `xml.etree.ElementTree.iterparse`
and clears finished elements (tiles reach 67 MB). A coordinate element is
**kept** only when its path is

`(bldg:Building | bldg:BuildingPart)/bldg:boundedBy/bldg:{Wall,Roof,Ground}Surface/bldg:lod2MultiSurface/gml:MultiSurface/gml:surfaceMember/gml:Polygon/gml:{exterior,interior}/gml:LinearRing/gml:posList`

(or a run of `gml:pos` children of such a LinearRing). Rings inside
`bldg:BuildingPart` are included.

**Excluded and counted** (reported in `filtered/<id>/tile_stats.json`):

- `bldg:lod2TerrainIntersection/gml:MultiCurve/.../gml:LineString/gml:posList`:
  terrain-intersection curves.
- `bldg:ClosureSurface` rings: virtual surfaces that close a BuildingPart
  against its neighbour. They are not physical walls or roofs, so they stay
  out, as specified.
- `bldg:lod2Solid`: in this product the solid lists only
  `gml:surfaceMember xlink:href="#UUID_..."` references to the boundedBy
  polygons, so taking boundedBy rings counts each polygon exactly once. Any
  inline geometry under `lod2Solid` is fatal, so a change in producer
  practice cannot silently double-count.

Any other coordinate-bearing element (`posList`, `pos`, `coordinates`,
`coord`) in an unknown context is fatal. So are: any `srsName` other than
the expected CRS, any `posList` whose `srsDimension` is not `3`, token
counts not divisible by 3, rings with fewer than 4 vertices, tokens that are
not plain decimals, and eastings outside 250,000-600,000 m.

**Values:** `float(token)` on every third token from offset 0. Python parses
the decimal text with correct rounding to the nearest binary64. There is no
rescaling or offset. The closing vertex, which repeats the first, is kept as
published. Values are packed with `struct` `'<d'` in document order. One
sample is `samples/<id>/vertex_easting_f64/<tile>.bin`. Tiles are never
merged or split. The index `min`/`max` come from the stored float64.

## Verification

`verify.sh` (`scripts/nrw_lod2.py verify`) re-checks each source's size and
sha256. It then re-derives every sample with an independent **regex
scanner** over the raw text (surface start/end tags, terrain/solid depth,
`posList`/`pos` bodies) rather than iterparse, and requires: byte-identical
output, the same kept-ring count, matching index fields (counts, sizes,
min/max, sample sha256), no constant sample, at least 100 distinct values
per sample, no duplicate samples, the manifest `sample_count` and
`total_size_bytes`, and the protocol floors and cap.

The parsers were self-tested on synthetic CityGML. One file covered an
interior ring, a ring built from `gml:pos` elements, a BuildingPart,
ClosureSurface and terrain exclusion, and an xlink-only lod2Solid. Others
had a wrong srsName, inline lod2Solid geometry, `srsDimension="2"`, or a
stray `lod2MultiCurve`. Both parsers produced the expected values on the
first file and rejected each faulty one. On two real tiles, iterparse and
regex output are byte-identical.

## Realized output (build of 2026-12-21)

- 214 samples, 8,342,134 float64 values, 66,737,072 bytes.
  Values per tile: min 3,847, median 17,851, max 242,402.
- 1,564,478 kept rings from 118,122 Buildings and 41,778 BuildingParts
  (1,051,521 Wall, 326,324 Roof and 144,324 Ground surfaces). 112 of the
  rings are interior rings. All rings are closed and built from `posList`;
  no `gml:pos` rings occur.
- Excluded and counted: 94,939 ClosureSurface rings (77,746 surfaces) and
  143,899 terrain-intersection curves. No inline `lod2Solid` geometry was
  found (it would be fatal).
- Every easting has at most 3 decimals. 8,360 values (0.10%) are whole
  metres and 66,721 (0.80%) are exactly representable in float32.
  Summed over tiles, 861,279 values are distinct within their own tile
  (about 10.3%).
- On every 10th sample (6.9 MB), zlib-9 compresses about 6.3x and xz -6
  about 10.3x.
- `verify.sh` reproduced all 214 samples byte for byte with the regex
  scanner, and `tools/autocollect/gate.py` passes.

## Signal character (probe on 2 real tiles, before the build)

- 1.5 MB tile: 1,186 kept rings, 6,159 eastings, 580 distinct.
  6 MB tile: 4,328 rings, 21,792 eastings, 2,246 distinct.
  About 10% of values are distinct, because each corner is re-stated by
  every adjacent wall, roof and ground ring.
- Only about 0.2% of eastings are whole metres, and about 0.7% are exactly
  representable in float32. The values sit on the 1 mm decimal lattice at
  about 3×10^5 m, which needs about 29 significant bits. float32 cannot hold
  it, so float64 is the honest width. (The scout card's figure of "18% whole
  metres / 1 m grid clipping vertices" was not reproduced. Buildings are
  assigned whole to one tile and can extend tens of metres past its
  1 km edge. They are not clipped.)
- zlib-9 / xz on the raw f64 stream: 6.3x / 9.0-9.6x. The data is
  repeat-rich, far from the noisy-float regime.
- Expected scale: about 4,000 eastings per MB of XML, so about 8-9 M values
  and about 65-75 MB of primary output from the 2.24 GB download (an
  extraction ratio of about 30:1, since XML text carries three coordinates
  plus markup per kept value).

## Files

- `sources.tsv`: the 214 pinned tiles (name, size, timestamp, ETag, sha256, URL)
- `discover.sh`: re-derives `sources.tsv` from the live listing (HEAD per tile for ETags)
- `download.sh`: live-listing check, then resumable per-tile `curl -fL -C -` into `.part` with size, CityModel and sha256 checks
- `build.sh`, `verify.sh`: wrappers around `scripts/nrw_lod2.py`
