# geofabrik_osm_densenode_latlon_e7_i32

OpenStreetMap node latitude and longitude in OSM's native fixed-point unit
(1e-7 degree, as int32), decoded from the DenseNodes groups of 44 pinned
Geofabrik `-260101` (2026-01-01) regional PBF extracts. Each extract yields one
whole latitude sample and one whole longitude sample, element-aligned, in file
order (ascending node id). Nothing is tiled or sharded.

Attribution: **© OpenStreetMap contributors, ODbL 1.0.** Extracts by Geofabrik GmbH.

## Source

- Server: <https://download.geofabrik.de/>. Region paths come from
  `index-v1-nogeom.json` (554 regions, fetched 2026-12-16). The pinned list is
  hard-coded in `sources.tsv`: region, file, URL, Content-Length, upstream MD5
  (from the `<file>.md5` companion) and Last-Modified.
- Selection: 44 Geofabrik leaf regions (no sub-extracts) with a `260101`
  snapshot between 3.0 and 21 MB. No two selected extracts share a land border,
  so buffered extract polygons duplicate very few nodes between samples. They
  are spread worldwide: European microstates and islands, five non-adjacent
  English counties, Bremen, La Rioja, Pacific and Indian Ocean island states,
  French overseas departments, small African states, four Chinese provinces
  and municipalities, Caribbean and Central American countries, PEI, DC and
  Delaware. Total download is 479,528,965 bytes.
- Every file starts with an `OSMHeader` written by osmium/1.14.0, with
  required features `OsmSchema-V0.6, DenseNodes`, optional feature
  `Sort.Type_then_ID`, and a replication timestamp on 2026-01-01 (e.g.
  andorra 1767302490 = 2026-01-01T21:21:30Z).
- License: <https://www.openstreetmap.org/copyright>: "OpenStreetMap® is open
  data, licensed under the Open Data Commons Open Database License (ODbL) by
  the OpenStreetMap Foundation (OSMF)."

## Decode (pure stdlib, `scripts/osm_pbf_dense.py`)

1. Fileblocks are read as `[uint32 BE len][BlobHeader][Blob]`. Only Blob
   field 3 `zlib_data` is accepted (raw, lzma, lz4, zstd and bzip2 fail
   loudly), and the inflated length must equal `raw_size`.
2. In each `PrimitiveBlock`, assert `granularity == 100`, `lat_offset == 0`
   and `lon_offset == 0`.
3. For every `PrimitiveGroup`, decode `DenseNodes` fields 1 (id), 8 (lat) and
   9 (lon): packed sint64, zigzag-decoded and prefix-summed from 0 within each
   group (the delta resets per group). Plain `Node` messages (field 1) are
   counted, and the build fails if any exist. Ways, relations and tags are
   skipped.
4. Assert strictly ascending node ids across the whole file,
   `|lat| <= 900,000,000` and `|lon| <= 1,800,000,000`.
5. DenseInfo is never emitted. The build fails if its changeset (field 3) or
   uid (field 4) carries any non-zero value. Public Geofabrik extracts store
   zero for both and point `user_sid` at the empty string, as confirmed on
   andorra.
6. Write `array('i')` little-endian (byteswapped on big-endian hosts).

With granularity 100 and zero offsets, degrees = 1e-7 × stored integer, so the
emitted int32 is exactly OSM's own coordinate integer. No rounding is done.

`osm_pbf_dense.py selftest` builds synthetic PBFs (multi-group and multi-block
files, interleaved way groups, extreme ±90/±180 values) and checks a byte-exact
round trip. It also checks that raw blobs, granularity 1000, out-of-range
latitudes and a non-2026-01-01 header are rejected, and that plain nodes are
counted. `build.sh` runs the self-test first.

## Output

- `samples/<id>/osm_densenode_lat_e7_i32/<region>.bin`
- `samples/<id>/osm_densenode_lon_e7_i32/<region>.bin`
- `index/<id>/samples.jsonl`: one row per sample, with min, max, sha256 and
  source extract.
- `filtered/<id>/ingest_stats.json`: per-extract node, group, way and relation
  counts, the DenseInfo field census and the header info.

The two series are separate homogeneous streams, never interleaved. If the
Strict v2 gate flags longitude as a sibling clone of latitude, keep latitude
only.

## Verify (`scripts/verify_dense.py`)

The verifier is an independent re-implementation that shares no code with the
build. It re-derives every stream with the full `(offset + granularity*raw)/100`
formula and an exact-lattice check, then compares the samples byte for byte.
It also checks index fields, sha256, min and max, per-region completeness,
duplicate samples, range limits, diversity (at least 5% distinct values and
at least 50% of steps changing), at least 1,000 values per sample, the
manifest `sample_count` and `total_size_bytes`, and the 1 GB cap.

## Realized output (build 2026-12-16)

- 2 series × 44 samples = 88 samples, with 65,191,830 nodes per series.
  Each series is 260,767,320 bytes, so the primary output totals 521,534,640
  bytes.
- Sample size: smallest 1,379,300 bytes (liechtenstein, 344,825 nodes),
  median about 5.7 MB, largest 12,054,128 bytes (east-timor, 3,013,532
  nodes).
- Zero plain `Node` messages in every file, every block has granularity 100
  with zero offsets, and DenseInfo changeset and uid are zero throughout.
- Strict v2 (`tools/autocollect/strict_v2.py gate`) returns verdict STRONG,
  with no redundant series, no sibling clones (lat and lon are not clones),
  and no fill or interleave warnings. The nearest reference family is a
  contact-engineering f32 height map at fdist 0.26, above the 0.15 clone
  threshold. best_bf is 2.33 for lat and 2.25 for lon, and the production
  gap is −13.5% for lat and −9.6% for lon.

## Notes

- A few nodes lie far outside their extract's polygon, because Geofabrik
  keeps complete ways and relations. Cape Verde (2 nodes), Samoa (1) and
  French Polynesia have latitude minima at exactly −60°, which are vertices
  of large maritime or boundary relations. These are genuine source values
  and are kept.
- Fiji, American Oceania and French Polynesia straddle the antimeridian, so
  their longitude streams jump between about +180° and −180°. In Fiji,
  142,589 nodes lie more than 10° from the median longitude.

- Node-id order mixes smooth runs of vertices along a way with jumps between
  changesets and ways. That order is the source's own file order, not an
  ordering chosen here.
- The extracts cover a range of latitudes and longitudes, but they share one
  unit, one lattice (1e-7 degree) and one generation process.
