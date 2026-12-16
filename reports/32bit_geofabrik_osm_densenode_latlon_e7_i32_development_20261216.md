# Geofabrik OSM DenseNodes latitude/longitude int32 development

## Outcome

Accepted `geofabrik_osm_densenode_latlon_e7_i32`. It holds OpenStreetMap node latitude and longitude in OSM's native fixed-point unit (1e-7 degree, stored as int32), decoded from the DenseNodes groups of 44 pinned Geofabrik `-260101` regional PBF extracts.

The recipe is distinct from the other accepted OSM material:
- `osm_daily_way_references_i64` holds way-to-node id topology from daily diffs.
- `protomaps_osm_z15_building_coords_i16` holds building vertices quantized to MVT tile space.
- Downstream `osm_pbf_primitive_blocks` is 8-bit container bytes.

The existing 32-bit coordinate families (geonames, geo_point, open_buildings) are all float32. This recipe is the first set of genuine fixed-point map-vertex coordinates in the corpus. Novelty kind: new content in a known modality.

## Source and rights

- Source: Geofabrik public extract server, <https://download.geofabrik.de/>. Region paths come from `index-v1-nogeom.json`.
- Files: 44 `<region>-260101.osm.pbf`, each pinned in `sources.tsv` by URL, Content-Length and upstream `.md5`. Total download is 479,528,965 bytes.
- Every file has an OSMHeader written by osmium/1.14.0. Required features are `OsmSchema-V0.6` and `DenseNodes`, the optional feature is `Sort.Type_then_ID`, and the replication timestamp is 1767302490 (2026-01-01T21:21:30Z).
- Licence: ODbL 1.0, "© OpenStreetMap contributors". openstreetmap.org/copyright: "OpenStreetMap is open data, licensed under the Open Data Commons Open Database License (ODbL)". Derived databases are share-alike, and attribution is kept in the manifest and README.
- Privacy: the Geofabrik public extracts "do not contain the user names, user IDs and changeset IDs". DenseInfo changeset and uid are zero everywhere, which the build asserts, and DenseInfo is never emitted.

## Shape and conversion

- Natural record: one regional extract. Each extract gives one whole latitude sample and one whole longitude sample, element-aligned, in the file's own order (ascending node id). Nothing is tiled.
- Decode is a pure-stdlib protobuf reader, in this order:
  1. Read zlib blobs only, and check `raw_size`.
  2. Assert granularity 100 and zero lat/lon offsets in every PrimitiveBlock.
  3. Zigzag-decode the packed sint64 id/lat/lon and prefix-sum them, resetting per DenseNodes group.
  4. Assert zero plain Node messages, strictly ascending ids, |lat| ≤ 9e8 and |lon| ≤ 1.8e9.
- Output is `array('i')` little-endian: exactly OSM's integer, with no rounding.
- Skipped: 7,754,040 ways, 82,310 relations, all tags and all DenseInfo.
- Lat and lon are separate homogeneous series, never interleaved.

## Accepted output

- Series: `osm_densenode_lat_e7_i32` and `osm_densenode_lon_e7_i32`, 44 samples each.
- Primary samples: 88
- Primary values: 130,383,660 (65,191,830 per series)
- Primary bytes: 521,534,640 (260,767,320 per series)
- Minimum sample: 344,825 values / 1,379,300 bytes (liechtenstein)
- Median sample: 1,398,079 values (gate)
- Maximum sample: 3,013,532 values / 12,054,128 bytes (east-timor)
- Strict v2: STRONG.

| | lat | lon |
|---|---|---|
| best_bf | 2.33 | 2.25 |
| top op | `zl.delta_int` | `zl.delta_int` |
| Nearest fdist | 0.263 | 0.278 |
| Production gap | −13.51% | −9.57% |

  The nearest family for both series is contact_engineering bjp_in625 f32 height. No redundant series, sibling clones, fill or interleave warnings.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: re-run by me; exit 0, 44/44 extracts re-derived and compared byte for byte, manifest totals matched.
- Independent decode: my own decoder (`/tmp/autocollect/.../mydecode.py`) shares no code with the build or the verifier. It reproduced the lat and lon samples exactly for liechtenstein, samoa and andorra, with granularity {100} and zero offsets.
- DenseInfo census (liechtenstein): changeset and uid are all zero. user_sid = 1 throughout and points at the empty string, so no personal data is present.
- Value sanity over all 44 extracts:
  - Median coordinates fall in the right places: andorra 42.54/1.55, DC 38.91/−77.01, east-timor −8.78/125.55.
  - Values use the full int32 range, so the width is honest.
  - Median |Δ| is 469-1,491 units, zero deltas are 0.4-3.2%, and about 99.9% of (lat, lon) pairs are unique per sample.
  - Antimeridian wrap (fiji, american-oceania, polynesie-francaise) and far-flung complete-relation vertices (−60° minima in cape-verde, samoa, polynesie-francaise) are genuine source content and documented in the README.
- Cross-sample duplication: at most 0.17% shared nodes (samoa vs american-oceania). Other neighbour pairs share 0-0.035%.
- Rights: I opened the OSM copyright page (ODbL) and the Geofabrik page (ODbL 1.0, user data removed) myself. No credentials appear in any script.
- Novelty: `novelty.py --url`/`--terms`/`--type`/`--instrument`/`--archive` and the downstream 32-bit family list show no int32 OSM coordinate family. Existing 32-bit geographic coordinates are float32 only.
