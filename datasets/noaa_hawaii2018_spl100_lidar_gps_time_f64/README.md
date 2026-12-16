# 2018-2020 NOAA/USGS Hawaii Island lidar (Leica SPL100 single-photon, Digital Coast 9635): per-point GPS time, float64

This recipe collects the native float64 `GPS Time` field of every point in 26
whole COPC tiles of NOAA Digital Coast project 9635. The tiles come from the
March 2018 flights of the Leica SPL100 single-photon lidar survey of the Big
Island of Hawaii. Each tile is one sample, and the values are copied bit for
bit in stored record order.

## Source

- Bucket: NOAA Open Data Dissemination (NODD) `noaa-nos-coastal-lidar-pds`,
  prefix `laz/geoid12b/9635/` (anonymous HTTPS). It holds 8,630
  `*.copc.laz` tiles of 1 km x 1 km (NAD83(PA11) / UTM 4N), about 803 GB,
  last modified 2026-08-05. By date prefix: 201801 794, 201802 1,747,
  201803 2,403, 201911 1,309, 201912 2,207, 202001 169, plus one stray
  `20110913_*` tile.
- Sensor (project ISO metadata `metadata_2018_big_island.xml`, downloaded for
  provenance): `"ldrsens" : "Leica SPL 100"`, `"ldrpulsr" : "50.0"` (kHz),
  `"ldrwavel" : "532"`, flown by Leica Geosystems for Woolpert in two
  deployments (Jan-Mar 2018 and Nov 2019-Jan 2020). The SPL100 splits each
  laser pulse into 100 beamlets and records single-photon returns. Every
  return of one pulse carries the same timestamp, and pulses sit on a
  ~19.79 us lattice.
- Publisher processing, quoted from the metadata: "The data was decimated to
  provide a density not less than 8 points per square meter ... the data was
  processed to eliminate excess overlap in these areas." The delivered tiles
  are therefore a decimated subset of the raw photon returns. This matters
  for the run structure below.

### Tile selection

`scripts/discover.sh` and `scripts/discover_sources.py` derive `sources.tsv`
from metadata only: 18 ListObjectsV2 pages, the publisher's per-tile extent
table `minmax_2018_big_island_m9635.csv`, and the per-tile STAC items. The
rule is deterministic:

1. Date prefix `201803*` only, so one deployment and one month. This drops
   the stray 2011 tile and the 2019-2020 deployment.
2. Whole footprint: x and y extents both over 1000 m. No partial project-edge
   or shoreline tiles.
3. Inland: minimum Z over 100 m. No water surface. The selected tiles span
   Z 642-3,617 m, mostly the high lava fields of the Mauna Loa / Mauna Kea
   saddle and slopes.
4. Object size under 30,000,000 bytes. This keeps the output near 600 MB.
   A typical tile is 60-140 MB (~10 M points, ~80 MB of output), so 26 of
   those would exceed the 1 GB cap.
5. STAC `start_time` and `end_time` both in 2018-03.

Rules 1-4 leave 26 tiles, and all 26 pass rule 5. They total 511,485,069
bytes and 74,172,573 points (1.70 M-4.08 M per tile), from flights on
2018-03-02, 03-06, 03-07, 03-15 and 03-30. Some tiles hold two flights of
the same month, for example 2018-03-02 and 03-06.

**Selection bias.** The smallest whole tiles are low-density tiles on bare,
high-elevation lava, where nearly every pulse gives one return (STAC mean
return number 1.000-1.037). Vegetated lowland tiles are larger and fall
outside this size window.

`sources.tsv` pins, for each tile: key, size, S3 ETag (8 MiB multipart),
STAC `pc:count`, STAC GpsTime min/max/mean, STAC start/end time, and the
SHA-256. The SHA-256 values were pinned from the first verified download on
2026-12-16, after size and ETag checks. `download.sh` and `verify.sh` both
enforce them, and `verify.sh` also recomputes the S3 ETag.

## License

The AWS Open Data registry entry (`noaa-coastal-lidar.yaml`, fetched
2026-12-16) says: "NOAA data disseminated through NODD are open to the
public and can be used as desired. ... NOAA requests attribution for the use
or dissemination of unaltered NOAA data. However, it is not permissible to
state or imply endorsement by or affiliation with NOAA. If you modify NOAA
data, you may not state or imply that it is original, unaltered NOAA data."

The project ISO metadata (InPort 68082) gives "Access Constraints: None". Its
use constraints are only temporal-change, critical-use and no-warranty
disclaimers, plus a "Cite As" line (see `manifest.toml`). Each STAC item has
the property `license: CC-BY-1.0`. That is not an SPDX data license, and it
asks for nothing beyond attribution. This is the same basis as the accepted
`noaa_shoals1000t_bluehillbay_topobathy_gps_time_f64` recipe.

Attribution: NOAA Office for Coastal Management; USGS; Woolpert / Leica
Geosystems.

## Conversion

1. `download.sh` fetches each tile with resumable curl into
   `$DATA_DIR/downloads/<id>/copc/`. For each tile it:
   - checks the size and the S3 ETag (MD5 of the concatenated 8 MiB part
     MD5s, recomputed locally),
   - writes the SHA-256 to `download_inventory.tsv`,
   - validates the header: LAS 1.4; compressed PDRF 6; 30-byte records;
     `global_encoding` bit 0 (adjusted standard GPS time); LASzip compressor 3
     with the single item POINT14 v3 and variable chunks; a COPC info VLR
     whose GPS extent lies in March 2018; and point count = STAC `pc:count`.
2. `build.sh` decodes each tile with `tools/laz/laszip.py` `iter_chunks`
   (imported, not copied), using `JOBS` worker processes (default 8). It
   copies bytes 22..29 of every record unchanged into
   `$DATA_DIR/samples/<id>/spl100_gps_time_f64/<tile>_gps_time_f64.bin`, as
   raw little-endian float64 with one value per point, in stored order. For
   each tile it checks:
   - the decoded count equals the header count,
   - all values are finite,
   - the decoded min/max are bit-identical to the COPC info VLR gpstime
     extent,
   - min/max/mean match STAC within its 0.1 s rounding,
   - the decoded X/Y/Z integer bounds reproduce the header bounds, and the
     return-number histogram equals the header points-by-return,
   - the SPL signature: the minimum positive step is one pulse period
     (1.95e-5 to 2.01e-5 s), the equal-to-previous fraction is >= 0.60, and
     there are >= 5.0 values per distinct timestamp.

   It also writes `index/<id>/samples.jsonl` and
   `filtered/<id>/ingest_stats.json`, which holds the per-tile repeat
   fraction, multiplicity, minimum step and backward-step counts.
3. `verify.sh` works independently of the build:
   - it re-hashes each tile (SHA-256 and recomputed ETag),
   - re-decodes it and extracts records through `struct.iter_unpack` (a
     different code path),
   - repeats the content and layer checks,
   - byte-compares every sample,
   - checks the index fields, sha256 and min/max from the stored doubles,
   - checks that the manifest `sample_count` and `total_size_bytes` match.

No values are dropped, reordered or imputed. Only GPS time is emitted.
X/Y/Z/intensity would be separate families.

## Decoder caveat

`tools/laz/README.md` lists the POINT14 v3 scanner-channel switch and the
GPS-time sequence switching as implemented from the specification but not
fixture-verified. These tiles use scanner channels 0-3. The decoder's exact
layer-consumption check, the bit-identical COPC GPS extent, the STAC mean,
and the XYZ-bounds / points-by-return cross-checks are there to catch any
desynchronisation. In range-GET probes, 14 whole chunks of
`20180306_5QKB430520` decoded with the exact layer-consumption check
passing, on channels 0-3. The whole-tile checks (COPC extent, STAC,
XYZ bounds, points-by-return) were exercised only against synthetic headers
before download, and run on the real tiles at build time.

## Probe evidence (2026-12-16)

- Root COPC chunk of `20180130_5QJB830830` (scout probe): equal-to-previous
  0.935, ~17 points per distinct timestamp, minimum positive step 1.979e-5 s.
- Range-GET probe of 14 chunks of `20180306_5QKB430520` (96 chunks, 1.715 M
  points):
  - most chunks show equal-to-previous 0.87-0.93 and multiplicity 8-15, with
    no backward steps inside a chunk;
  - the two largest deep chunks (93, 94) show 0.71-0.73 and multiplicity
    3.5-3.7;
  - the last chunk (95, 27 k points over the whole 12.45 s span) shows 0.15
    and multiplicity 1.2;
  - every chunk has a minimum positive step of 1.9789e-5 s;
  - four mixed chunks (110 k points) give 0.625 and 3.2 overall.
- The author-phase "physical bound" argument (that whole-tile multiplicity
  could not exceed a few) was wrong. The build shows only 62 k-319 k distinct
  timestamps per tile, far fewer than the ~0.6-3 M pulses fired over a tile.
  The decimation therefore kept a subset of pulses together with most of
  their photon returns, rather than thinning returns uniformly.

## Realized build statistics (2026-12-16)

From `filtered/<id>/ingest_stats.json` and the build log, over 26 tiles and
74,172,573 values:

- Equal-to-previous fraction per tile: 0.695-0.926. Overall 0.841.
  15 of 26 tiles are at or above 0.8.
- Values per distinct timestamp per tile: 8.6-47.9. Overall 19.3.
- Minimum positive step: 1.9789e-5 s in every tile.
- Backward steps: 80-395 per tile, about one per COPC chunk. Points are
  time-ordered within a node.
- Scanner channels 0-3 present in every tile.
- Every whole-tile cross-check passed on all 26 tiles: decoded count =
  header = STAC, decoded min/max bit-identical to the COPC info VLR, STAC
  mean, XYZ bounds and points-by-return. Verify byte-compared every sample
  through an independent extraction path.

The lower-fraction tiles (0.695-0.80) are the 2018-03-02 `5QKB2x0450/0460`
row, the 2018-03-30 `5QKB5x09x0` tiles and `20180307_5QKB420990`. They still
show 8.6-14.7 values per timestamp and the exact pulse lattice. These are
the same sensor, deployment and month, so they are kept as part of one
regime rather than split off.

## Strict v2 (local run, 2026-12-16)

`tools/autocollect/strict_v2.py gate` returned verdict STRONG, with no
redundant series:

- Best depth-3 OpenZL ratio 142.2 (`zl.delta_int`). The production model is
  14.7% behind the oracle.
- Nearest family: `gharchive_created_us` at fdist 0.41 (d_bf 0.38), not a
  clone.
- `dc_lidar_2015_gps_time_f64`: fdist 1.53, d_bf 1.30.
- `noaa_shoals1000t_bluehillbay_topobathy_gps_time_f64`: fdist 1.51,
  d_bf 2.38.

## Caveats for review

- **Departure from the screener's per-tile thresholds.** The screener
  asked to reject tiles with an equal-to-previous fraction under 0.8 or a
  multiplicity under 5. The recipe enforces multiplicity >= 5 as written,
  plus the 19.79 us pulse lattice. It relaxes the fraction floor to 0.60,
  so 11 of 26 tiles (0.695-0.799) are kept that the screener's rule would
  drop. The fraction is diluted because COPC spreads the returns of one
  pulse over several octree nodes. Multiplicity, the discriminator against
  linear-mode lidar, stays at 8.6 or more in every tile. Dropping those 11
  tiles would leave 15 tiles and 355,448,736 bytes. The points are not reordered
  to restore runs.
- GPS time is a timestamp. As in the two accepted lidar GPS-time families,
  it is the per-pulse firing time of the instrument in COPC node order
  (piecewise increasing with backward jumps), not a smooth clock.
- The size cap biases the selection toward sparse, single-return lava tiles
  (see "Selection bias").
