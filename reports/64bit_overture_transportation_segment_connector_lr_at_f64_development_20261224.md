# Overture transportation segment connector linear-reference `at` float64 development

## Outcome

Accepted `overture_transportation_segment_connector_lr_at_f64`. The recipe holds the per-connector linear-reference position `connectors[].at` of Overture Maps transportation segments, read as native parquet DOUBLE.

The closest family by measurement type is the accepted `usgs_nhd_hu8_flowline_route_measure_f64` (NHD per-vertex route measures, a monotone 100 → 0 sawtooth on a 1/8000 lattice). This recipe has a different regime: per segment, an exact 0.0, then ascending 9-decimal interior junction fractions, then an exact 1.0. Strict v2 does not rank NHD as nearest at all. The nearest family is `pglib_opf_matpower_cases_numeric:gencost_matrix_f64`, at fdist 0.408. The verdict is STRONG, and the production-model gap is -13.81%.

## Source and rights

- **Source:** Overture Maps Foundation release `2026-12-16.0`, `theme=transportation/type=segment`, from the public anonymous AWS Open Data bucket `overturemaps-us-west-2`.
  - 128 ZSTD GeoParquet files, 73.08 GB in total.
  - Produced by parquet-cpp-arrow 17.0.0, Overture schema 2.1.0.
- **Pinned files:** 64 keys (part-00000, 00002, …, 00126), with whole-file sizes summing to 35,913,156,079 bytes and S3 multipart ETags, in `files.tsv`. A single ListObjectsV2 call checks every pin (128 listed, 64 pinned, all matching).
- **License:** ODbL-1.0. The Transportation section of https://docs.overturemaps.org/attribution/ reads: "License for theme: ODbL © OpenStreetMap contributors. Available under the Open Database License. Data from TomTom." `download.sh` re-checks this sentence. Citation: © OpenStreetMap contributors; Data from TomTom; Overture Maps Foundation.
- **Retention:** Overture keeps about 2 monthly releases, so the pin may expire around February 2027. `download.sh` then stops with an explicit message naming two recovery paths: the Azure mirror (via `OVERTURE_BASE_URL`), or re-pinning `files.tsv` under the same rule.

## Shape and conversion

- **Fetch:** curl HTTP range requests only, 227,735,818 bytes in total. For each file it fetches:
  - the 8-byte tail,
  - the footer (about 2 MB),
  - the 12 column chunks of `connectors.list.element.at` for row groups 0-11.

  Each range must return HTTP 206 with the exact length. Each chunk must tile its pages exactly, match the footer's value and row counts, and decode fully to finite values in [0,1].
- **Decode:** `scripts/ovpq.py`, a pure-stdlib reader adapted from the accepted `minipq.py` with ZSTD in place of snappy. It handles Thrift compact, the RLE/bit-packed hybrid, and a dictionary page with RLE_DICTIONARY indices. A synthetic self-test runs first in both build and verify; it also covers PLAIN fallback, DATA_PAGE_V2 and def levels 0-4.
  - Realized pages: 768 dictionary pages plus 768 v1 RLE_DICTIONARY pages.
  - Dictionary bytes are copied unchanged.
- **Value policy:** a value is emitted only at definition level 4 (max def 4, max rep 1). The realized output has no def<4 levels. NaN, infinity or values outside [0,1] are fatal. The 0.0/1.0 endpoints are genuine stored values and are kept.
- **Sample rule:** one sample per partition file, holding the values of row groups 0-11 in stored row-group, segment and list order. Sample geometry is `source_record_measurement`, and `natural_record_kind = spatial_partition_file_leading_row_groups`.
- **Not collected:** the sibling `between` LR ranges, `connector_id` and geometry.

## Accepted output

| Item | Value |
|---|---|
| Series | `connector_at_f64`, primary, `native_numeric`, float64 IEEE-754 little-endian |
| Samples | 64 |
| Values | 42,641,931 |
| Bytes | 341,135,448 |
| Sample size | 548,166 to 900,859 values (4.4-7.2 MB); median 649,882 (upper middle) or 645,040.5 (mean of the two middles) |
| Segments | 16,727,718 |
| Value mix | 16,727,782 zeros (39.2%), 16,727,736 ones (39.2%), 9,186,413 interior (21.5%) |
| Interior share per sample | 0.039 (part-00036) to 0.404 (part-00030) |
| Largest single-value share in any sample | 0.481 |
| Interior values that are float32-exact | 25 of 9,186,413 |

All values lie in [0,1], with min 0.0 and max 1.0 computed from the stored f64. There are no negative zeros.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself, and it passed in 30 s. The self-test passed, then every sample was re-decoded from the local chunks and matched byte for byte.
- **Network:** `build.sh`, `verify.sh` and the scripts contain no network calls. The download log shows license_validation=ok, listing_validation=ok, 64 files and 227,735,818 range bytes.
- **Bytes:** I read 6 samples (parts 0, 30, 36, 64, 104, 126) with `struct`.
  - Each stream splits into `[0.0, ascending interior…, 1.0]` segments, and none of about 1.6M segments is non-monotone.
  - Every interior value is on the 1e-9 lattice; about 90% have 9 decimals.
  - Interior quantiles are roughly uniform.
  - Interior values are almost all distinct and compress only 1.06x with zlib.
  - The whole stream compresses 2.45x-21.75x, depending on how many junctions the region has.
- **Width:** float64 is honest. Upstream ships only DOUBLE, and an integer ×1e9 re-coding would be a local remap.
- **Rights:** I opened the downloaded attribution page and confirmed the Transportation ODbL / OSM / TomTom sentence. ODbL has precedent in the corpus (geofabrik_osm_densenode_latlon_e7_i32, protomaps_osm_z15_building_coords_i16). There are no credentials and no personal data.
- **Novelty:** `novelty.py --url` crashes (an IPv6 netloc parse bug inside the corpus walk, a tooling issue). I checked by `--terms` and by grepping the manifests, registry and ledger instead. Nothing ingests Overture: the only hit is an accepted Minecraft heightmap that lists Overture as an upstream input. There are no downstream hits. `--type` finds only the NHD route-measure family, which is a different regime per Strict v2.
- **Interleave advisory (lag 2, ratio 0.0):** this comes from the variable-length `[0, interior…, 1]` list motif of a single field. It is not a multi-component interleave, so I verified it as a false positive. There are no redundant series, sibling clones or fill warnings.
- **Volume:** the release holds about 768M values; the recipe takes 64 evenly spaced files of 128, each bounded to 12 of 128 row groups. Leading-prefix bounding has precedent in accepted recipes.
