# Overture Maps transportation segments: connector linear-reference position `connectors[].at` (float64)

Every Overture transportation **segment** (a road, rail or water centreline between network
nodes) lists the GERS **connectors** that lie on it. Each connector entry carries `at`, the
connector's position along the segment geometry as a fraction of segment length (0..1). This
recipe collects that `at` value, as the native parquet DOUBLE, for a bounded, evenly spread
subset of release **2026-12-16.0**.

- Source: Overture Maps Foundation, AWS Open Data bucket `overturemaps-us-west-2`,
  `release/2026-12-16.0/theme=transportation/type=segment/` (128 GeoParquet files, 73.08 GB,
  ZSTD, parquet-cpp-arrow 17.0.0, Overture schema 2.1.0).
- License: **ODbL-1.0**. Attribution: © OpenStreetMap contributors; Data from TomTom; Overture
  Maps Foundation. Evidence: <https://docs.overturemaps.org/attribution/>, Transportation
  section: "License for theme: ODbL © OpenStreetMap contributors. Available under the Open
  Database License. Data from TomTom." `download.sh` re-checks that sentence.
- Series: `connector_at_f64`, primary, `native_numeric`, little-endian IEEE-754 binary64,
  bytes copied unchanged from the parquet values.

## Sample rule

- **Files**: every 2nd partition file, i.e. `part-00000`, `part-00002`, ..., `part-00126`
  (64 of 128). The files are spatially sorted, so an even stride spreads the subset over the
  globe. Keys, sizes and S3 ETags are pinned in `files.tsv`.
- **Row groups**: within each file, the fixed leading count of **row groups 0-11** (12 of
  128, about 250k segments).
- **One sample per file**: the `at` values of those row groups, concatenated in stored
  row-group, segment and list order. A segment holds only about 2.2 values, so the
  partition file is the record unit. It is bounded to its leading row groups because whole
  files would be about 48 MB of f64 each (about 6 GB for all 128).
- Realized scale (build 2026-12-24): 42,641,931 values in 64 samples, 341,135,448 bytes;
  per sample 548,166-900,859 values (median 649,882), i.e. 4.4-7.2 MB.

## Missing values and value policy

The parquet leaf is `connectors.list.element.at`, with max definition level 4 and max
repetition level 1. A value is emitted only where def == 4.

- Null lists (def 0), empty lists (def 1), null elements (def 2) and null `at` (def 3)
  emit nothing. They are counted per sample in the index (`def_level_counts`); none were
  seen in the probes.
- Exact `0.0` and `1.0` segment endpoints are genuine stored values and are kept.
- NaN, infinity, values outside [0, 1], and any page, value-count or row-count mismatch
  are fatal.

## Pipeline

1. `download.sh` (curl only; about 170 MB of HTTP range requests):
   - Checks the license sentence on the attribution page.
   - Makes one S3 ListObjectsV2 call. Every pinned key must be listed with the pinned size
     and multipart ETag.
   - Per file, fetches the last 8 bytes (footer length plus `PAR1`), then the footer range
     (about 2 MB). `scripts/overture_at.py footer` parses it and prints the byte ranges of
     the 12 `connectors.list.element.at` column chunks (about 15-150 KB each).
   - Each range must come back as HTTP 206 with the exact length. Each chunk must then pass
     `check-chunk`: the pages tile the chunk, the value counts equal the footer's, and a
     full decode gives the footer's row count and only finite values in [0, 1].
   - Re-runs reuse validated files.
2. `build.sh`:
   - Runs the synthetic decoder self-test (`scripts/selftest_ovpq.py`).
   - Decodes the local chunks with `scripts/ovpq.py`, a pure-stdlib reader adapted from
     the accepted `minipq.py`. It handles Thrift compact, the RLE/bit-packed hybrid, a
     dictionary page with RLE_DICTIONARY indices, PLAIN fallback mid-chunk, multiple pages,
     DATA_PAGE_V2, and ZSTD via stdlib `compression.zstd` or the `zstd -dc` CLI.
   - Writes `samples/<id>/connector_at_f64/part-NNNNN_rg000-011.f64le.bin` and
     `index/<id>/samples.jsonl`. Index min/max are computed from the stored f64. The index
     also records zero, one and interior shares, the negative-zero count, the count of
     float32-exact interior values, segments and the def histogram.
3. `verify.sh`:
   - Re-runs the self-test and re-decodes every sample from the local chunks, comparing
     the bytes.
   - Checks the index fields, finiteness, the [0, 1] range, sha256, that no single value
     reaches 80%, at least 100 distinct values, no duplicate samples, the floors, the 1 GB
     cap, and the manifest totals.

## Release retention and recovery

Overture keeps only about two monthly releases on S3. On 2026-12-24 the bucket listed
`2026-11-18.0` and `2026-12-16.0`, so this pin may expire around February 2027. If the pinned
keys are missing, `download.sh` stops with an explicit message. Two recovery paths:

1. Azure mirror (same keys and sizes, checked by HEAD on 2026-12-24):
   `OVERTURE_BASE_URL=https://overturemapswestus2.blob.core.windows.net bash download.sh`.
   Sizes are still checked; S3 ETags are skipped.
2. Re-pin `files.tsv` to a current release (`?list-type=2&prefix=release/`), keeping the
   same rule (even parts, row groups 0-11). Then rebuild and update the manifest totals.

## Observations from probes (part-00000 rg0 and rg0-11, part-00077 rg60)

- The stream opens `0, 1, 0, 1, ...`. Nearly every segment has exactly one `0.0` and one
  `1.0`. Interior connectors, i.e. mid-segment junctions, appear between them.
- part-00000, row groups 0-11:
  - 556,521 values in 252,828 segments
  - zero share 0.454, one share 0.454, interior share 0.091
  - 50,865 distinct values; 0 interior values are float32-exact
  - zlib -9 compresses it 9.9x, xz 10.5x
- part-00077, rg60: zero/one shares 0.466 each.
- Interior values have at most 9 decimals.
- Over the full build, zeros exceed the segment count by 64 and ones by 18, so a handful of
  segments carry a second connector at an endpoint (kept as stored).

## Exclusions and caveats

- Only `at` is collected. The sibling `between` linear-reference ranges (road_flags,
  speed_limits, level_rules, names.rules, ...) are deliberately not added, as are
  `connector_id` and the geometry. Road, rail and water subtypes are kept together because
  `at` has identical semantics for all of them.
- The material is dominated by the endpoint motif. Realized over all 64 samples: 16,727,782
  zeros (39.2%), 16,727,736 ones (39.2%), 9,186,413 interior values (21.5%) from 16,727,718
  segments. Per sample the interior share ranges from 0.039 (part-00036) to 0.404 (part-00030), and
  the largest single-value share in any sample is 0.481, below the 80% fill limit. No
  negative zeros and no def<4 levels occur.
- The interior lattice is 1e-9, so an integer re-coding is conceivable. Upstream ships only
  DOUBLE, however, and only 25 of 9,186,413 interior values round-trip through float32.
- Related family: `usgs_nhd_hu8_flowline_route_measure_f64` (NHD per-vertex route measures,
  a monotone 100 -> 0 sawtooth on a 1/8000 lattice). Overture `at` is a different regime:
  alternating exact endpoints, with unique 9-decimal interior fractions.
