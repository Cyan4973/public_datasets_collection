# NOAA NGS 2019 Topobathy Lidar, U.S. Virgin Islands: native LAS int32 Z codes

One coherent material: the stored signed int32 **Z** field of every point record
in 60 complete COPC tiles from a single NOAA National Geodetic Survey
topobathymetric lidar project, Digital Coast ID **9413** ("2019 NOAA NGS
Topobathy Lidar: U.S. Virgin Islands"). The data were acquired by Leading Edge
Geomatics with a **Riegl VQ-880-G II** (green + NIR) from January 20 to June 2,
2019, and repackaged by NOAA OCM as LAS 1.4 point data record format 6 COPC
(`.copc.laz`) on the GEOID18 vertical datum.

- Source: NOAA NODD bucket `noaa-nos-coastal-lidar-pds`, prefix
  `laz/geoid18/9413/` (anonymous HTTPS). InPort item 65631.
- License: NOAA NODD open data / US Government work. AWS Open Data Registry
  (`noaa-coastal-lidar.yaml`): "NOAA data disseminated through NODD are open to
  the public and can be used as desired." Attribution requested; no endorsement
  implied. The pinned project metadata states "Access Constraints: None".

## Sample definition

- One sample = one complete 1 km x 1 km COPC tile
  (`vi_block_{A,B}/<date>_<E>e_<N>n.copc.laz`).
- Values: bytes 8..11 of every 30-byte PDRF-6 record (LAS `Z`, signed int32
  little-endian) in stored file order. That order is the COPC octree-node
  (chunk) order written by OCM. No scale or offset is applied, and nothing is
  sorted, filtered, sharded or concatenated.
- Height in metres = `Z * 0.01 + z_offset`. Every tile has scale 0.01 (download
  and build reject any other). The per-tile header Z offset (96.2..302.3 m
  across the 60 tiles) is stored in `samples.jsonl` as metadata (`z_scale`,
  `z_offset`), not as a series.
- Output: `samples/<id>/usvi_topobathy_z_code_i32/<block>__<tile>.bin`, one
  sample per tile.

## Scope and selection (content-blind)

`discover.sh` pages the full S3 ListObjectsV2 listing (2,377 keys). That
listing holds 1,179 `.copc.laz` tiles (103.7 GB): 665 in vi_block_A and 514 in
vi_block_B. `scripts/select_tiles.py` keeps tiles of 4,000,000..20,000,000
bytes, which leaves 178. It sorts the eligible keys of both blocks together by
full key and takes 60 at evenly spaced positions `(2*i*n + n) // 120`. The
result is 42 tiles from block A and 18 from block B, spread over 15 flight
dates (2019-03-02 .. 2019-04-29). The size band only bounds the download: it
drops tiny edge slivers and the large dense-land tiles. No point content is
inspected. `scripts/probe_headers.py` then reads each selected tile's
375-byte header with a range GET and pins the point count and Z offset.

The realized output, which follows from the pinned header counts and is
enforced by download, build and verify:

- 60 samples and 114,616,307 values
- 458,465,228 bytes of primary output
- download of 736,507,407 bytes of tiles plus a 66,200-byte metadata XML
- median sample of 2,083,136.5 points (range 719,513 .. 3,185,626)

## Pipeline

1. `download.sh`: resumable curl (`-C -`, speed-limit/speed-time, no
   `--max-time`) of the metadata XML (size, SHA-256 and lineage strings
   checked) and the 60 tiles. `scripts/check_payload.py` validates each tile:
   - exact size and S3 ETag (single-part MD5, or MD5 of 8 MiB part MD5s)
   - LAS 1.4, compressed PDRF 6 with 30-byte records, scale 0.01
   - the pinned point count and pinned Z offset

   An invalid tile is moved aside and the script fails. SHA-256s go to
   `download_plan.tsv`.
2. `build.sh` (local only, `JOBS` processes) runs `scripts/build_z.py`. It
   decodes with the repository decoder `tools/laz/laszip.py` (imported, not
   copied), slices out the Z bytes, and checks:
   - decoded count against the header and the pin
   - the 15 points-by-return counts
   - X/Y/Z within the header bounds
   - per sample: at least 64 distinct values and no single value above 50 %

   It writes the samples, `index/<id>/samples.jsonl` (min/max from the stored
   int32, sha256, z_scale, z_offset, source tile/url) and
   `filtered/<id>/ingest_stats.json`, which holds per-tile classification
   counts, decoded height range and dominant share.
3. `verify.sh` runs `scripts/verify_z.py`. It independently re-decodes every
   tile and extracts Z through a different code path
   (`struct.iter_unpack('<8xi18x')`). It byte-compares every sample, then
   checks the index fields, sha256/min/max, Z offset/scale, stray files,
   floors, the 1 GB cap, and the manifest's `sample_count` and
   `total_size_bytes`.

## Probe evidence (2026-12-22, author)

Five selected tiles were fetched to scratch and decoded with build and verify:

- Header and decoded point counts agree; build and verify pass.
- A one-byte corruption is detected.
- Codes per tile run from about -21,041..21,041 to -30,280..30,280, with
  887..2,878 distinct values.
- The dominant value covers at most 2.3 % of a tile.
- Classes seen: 1, 2, 7, 41 and 45 (block B probes carry class 2 rather than
  41/45).

A Strict v2 gate on those five tiles (`tools/autocollect/zlsim.py gate` on a
scratch manifest) returned **STRONG**:

- nearest family fdist 0.59 (elexon BMRS bid price i32)
- best_bf 4.98 with top op `zl.range_pack`
- production gap -0.23 %
- no fill warning

### Full build (60 tiles)

- 60 samples, 114,616,307 int32 values, 458,465,228 primary bytes, median
  2,083,136.5 values per sample; build 37 s and verify about 40 s with JOBS=60.
- Per-tile code ranges span -21,041..21,041 to -34,308..34,308, with 719..10,176
  distinct values. The largest dominant-value share is 3.98 %.
- Classes over all points: 1 (71.5M), 41 (18.7M), 45 (19.8M), 7 (2.37M),
  2 (1.88M), 40 (0.30M).
- Strict v2 (`zlsim.py gate`, all 60 samples): **STRONG**. Nearest family is
  elexon BMRS offer price i32 at fdist 0.54 (d_bf 4.74, c_top3 2.77, not a
  clone). best_bf 5.61 with top op `zl.tokenize_numeric_sorted`, production gap
  -0.2 %, no fill, interleave or sibling warnings. The swisstopo LAS Z recipe
  is not among the nearest neighbours.
- `gate.py` warning: its sampled scan saw values -31,215..33,304 and flags them
  as a "possible hollow width". The full range ±34,308 does not fit in int16,
  and int32 is the native LAS Z storage width (see Caveats).

## Caveats

- Width: the codes need about 17 signed bits, so the top int32 bytes are sign
  extension. int32 is the native LAS storage width, which is the same situation
  as the accepted `swisstopo_swisssurface3d_alps_las_z_i32`.
- Novelty: this is the same quantity (a LAS Z code) as the swisstopo alpine
  recipe, but from a different regime. It comes from a green-laser topobathy
  sensor over sea and island terrain, with signed codes centred by the OCM
  offset, in COPC octree order. Other NOAA COPC recipes in the corpus use other
  fields: Potomac intensity u16, Maine classification u8, Blue Hill Bay
  gps_time f64, and Hawaii gps_time f64.
- The OCM metadata is compiled dynamically. The tiles are pinned by size, ETag
  and header facts, so a re-upload fails loudly rather than drifting.
- Decode speed: pure-Python LAZ decodes about 85k points/s per process, so
  build and verify each take about 115M / (85k x JOBS) seconds.
