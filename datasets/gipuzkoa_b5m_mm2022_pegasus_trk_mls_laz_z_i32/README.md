# Gipuzkoa b5m 2022 road mobile-mapping lidar: native LAS int32 Z codes

One coherent material: the stored signed int32 **Z** field of every point record
in 63 complete 100 m x 100 m LAZ tiles of a single vehicle-borne mobile laser
scanning survey. The survey is the Gipuzkoa Provincial Council's (Diputación
Foral de Gipuzkoa, b5m geoportal) road point cloud 2022, series record
**GFA.MM22** ("Road point cloud of Gipuzkoa 2022. Ellipsoidal height."),
surveyed in August 2022 with a **Leica Pegasus TRK** mobile mapping system and
processed with Cyclone Orbit / LAStools / PDAL. Every tile is LAS 1.2, point
data record format 3 (34-byte records: XYZ, intensity, GPS time, RGB), LASzip
compressor 2 with POINT10 v2 + GPSTIME11 v2 + RGB12 v2 and 50,000-point
chunks. Scale is 0.001 m and the Z offset is 0. Heights are ETRS89 ellipsoidal.

- Source: https://b5m.gipuzkoa.eus/lidar/2022/22_mo/ (anonymous HTTPS, byte
  ranges supported). Only the ellipsoidal folder `22_mo` is used. The
  orthometric twin `22_mo_RedNAP08` is a different vertical datum (a different
  family) and is never read.
- License: CC BY 4.0, evidenced at series, per-object and site level.
  - Series: the GeoNetwork ISO 19139 record
    https://b5m.gipuzkoa.eus/geonetwork/srv/api/records/GFA.MM22 ("Road point
    cloud of Gipuzkoa 2022. Ellipsoidal height."), whose online resource is the
    whole folder `https://b5m.gipuzkoa.eus/lidar/2022/22_mo/`, states "No
    limitations to public access", "No conditions apply to access and use" and
    "CC BY 4.0", and names the Leica Pegasus TRK.
  - Per object: b5m publishes one record per 1 km sheet. The record
    `GFA.MM22.<sheet>` of each of the 63 selected zips states the same three
    constraints, and its online resource is exactly
    `https://b5m.gipuzkoa.eus/lidar/2022/22_mo/<sheet>_22_mo.zip`.
  - Site: the b5m legal page
    https://b5m.gipuzkoa.eus/web5000/en/legal-information/ says "All content of
    this website is licensed under a Creative Commons International (CC BY
    4.0) license".
  - The use-limitation text says the data has no official map category and
    "should not be used for any type of certificate". That is a fitness
    disclaimer, not a use restriction.
  - `download.sh` fetches the series record and all 63 sheet records. It fails
    unless the series record contains `Ellipsoidal height. (GFA.MM22)`, the
    three constraint strings, `Leica Pegasus TRK` and
    `<gmd:URL>https://b5m.gipuzkoa.eus/lidar/2022/22_mo/</gmd:URL>`, and unless
    every sheet record contains `Ellipsoidal height. (GFA.MM22.<sheet>)`, the
    three constraint strings and its own `<gmd:URL>...<sheet>_22_mo.zip</gmd:URL>`.
    A cached sheet record is reused only if it passes the same checks. Sheet,
    URL, bytes and SHA-256 of every record go to
    `downloads/<id>/records/records.tsv`.
  - Earlier revisions cited the record of sheet PR37 (`GFA.MM22.PR37`). That
    record covers a single sheet that is not in the selection, so it was
    replaced by the series record plus the per-sheet records above.
- Attribution: Diputación Foral de Gipuzkoa / Gipuzkoako Foru Aldundia, b5m,
  "Road point cloud of Gipuzkoa 2022. Ellipsoidal height." (GFA.MM22).

## Sample definition

- One sample is one complete delivered LAZ tile `<sheet><row><col>_22_mo.laz`
  (100 m x 100 m). The tile is a member of the 1 km sheet zip
  `<sheet>_22_mo.zip`.
- Values are bytes 8..11 of every 34-byte PDRF-3 record (LAS `Z`, signed int32
  little-endian), in stored file order. That order is the producer's export
  order: spatially binned, not GPS-time order. No scale or offset is applied,
  and nothing is sorted, filtered, sharded or concatenated.
- Height in metres = `Z * 0.001` (ellipsoidal). Scale and offset are stored in
  `samples.jsonl` as metadata (`z_scale`, `z_offset`), not as a series.
- Output: `samples/<id>/b5m_mm2022_mls_z_code_i32/<member stem>.bin`.
- Not emitted: X and Y (a quasi-sorted staircase in this binned order),
  intensity, GPS time, RGB and the classification byte (all points are class 0).

## Scope and selection (content-blind)

`discover.sh` saves the live directory listing (100 sheet zips, 20.93 GB). It
then runs `scripts/list_members.py`, which gets each zip's size with a HEAD
request, range-GETs the zip tail and parses the central directory with
`struct`. That gives 1,184 members, of which 884 are LAZ (all deflate, method
8, no data descriptors); the rest are PNG/PGW coverage grids and README txt
files. The member list comes from the live listing, so index sheets without a
zip (e.g. NQ47) never appear.

`scripts/select_tiles.py` keeps LAZ members whose compressed size is
5,000,000..15,000,000 bytes and takes the **first such member by name from
every zip**. 63 of the 100 zips have one. The band only bounds download and
pure-Python decode time: it drops slivers where a road just touches a tile
(down to 337 bytes) and the big dense tiles (up to 198 MB). No point content
is inspected. For each pick, the script pins:

- the member span: local header offset up to the next member's offset
- the local-header data offset, CRC32, and compressed and uncompressed sizes
- the LAS header's legacy point count and min/max Z

The header facts come from a small range GET plus partial inflate. The script
also checks LAS 1.2, PDRF 3 (byte 104 = 0x83), 34-byte records, scale 0.001,
Z offset 0, and system identifier "Leica Pegasus TRK". All 63 tiles report
software "Cyclone Orbit LASTools PDAL".

Realized output (from the pinned header counts, enforced by download, build
and verify):

- 63 samples and 99,477,372 values
- 397,909,488 bytes of primary output
- median sample of 1,537,581 points (range 586,804 .. 2,619,391)
- header Z range over the selection: 46.572 .. 674.272 m (codes are positive
  here; other tiles of the survey, e.g. in sheet QT79, go below 0 m)
- download: 627,592,095 bytes of member spans out of 63 zips, inflating to
  627,498,804 bytes of LAZ; plus the 38.6 kB series record GFA.MM22 and
  the 63 per-sheet records (2,438,727 bytes in total on 2026-12-24)

## Pipeline

1. `download.sh` fetches the series record GFA.MM22 and the 63 per-sheet
   records GFA.MM22.<sheet> and checks their strings (see License). It then
   fetches each member span with curl byte ranges, using up to `PARALLEL`
   (default 4) connections. curl's `-C -` replaces `-r`, so resume is manual:
   each attempt asks only for the missing tail of the `.part` file and
   appends it. Transfers are bounded by stall limits
   (`--speed-limit 1024 --speed-time 120`), never `--max-time`.
   `scripts/extract_member.py` checks:
   - the local header (signature, method 8, flag bit 3 clear, name, and
     header + data length equal to the span)
   - a full inflate with no trailing bytes, to the pinned size and CRC32
   - the LAS header facts (1.2, PDRF 3, 34 B, scale, Z offset 0, system id,
     point count, header Z bounds)

   A cached LAZ is reused only if its CRC32 matches. SHA-256s go to
   `download_plan.tsv`.
2. `build.sh` (local only, `JOBS` processes, default min(32, cpus)) runs
   `scripts/build_z.py`. It decodes with the repository decoder
   `tools/laz/laszip.py` (imported, not copied), requires compressor 2 with
   the three v2 items, slices out the Z bytes, and checks:
   - the decoded count against the header and the pin
   - the 5 legacy points-by-return counts
   - X/Y/Z within the header bounds
   - per sample: at least 64 distinct values and no single value above 50 %

   It writes the samples, `index/<id>/samples.jsonl` (min/max from the stored
   int32, sha256, z_scale, z_offset, source zip/member/CRC/url) and
   `filtered/<id>/ingest_stats.json`.
3. `verify.sh` runs `scripts/verify_z.py`. It independently re-decodes every
   tile and extracts Z with `struct.iter_unpack('<8xi22x')`. It byte-compares
   every sample and checks:
   - every code times 0.001 lies within the pinned header Z bounds
   - index fields, sha256 and min/max
   - no stray files
   - floors and the 1 GB cap
   - the manifest's `sample_count` and `total_size_bytes`

## Author probe evidence (2026-12-24)

- Three selected tiles (MQ8841, MT4204, NR5869; 0.59M, 1.52M and 2.62M
  points) were range-fetched, inflated (CRC32 matched) and decoded with
  `build_z.py`. Decoded counts, points-by-return and X/Y/Z bounds agree with
  the headers. They have 7,346..44,583 distinct codes, a dominant-value share
  of at most 0.25 %, and every point is class 0. Decode runs at about 100k
  points/s per process.
- An end-to-end run of `download.sh` / `build.sh` / `verify.sh` on a two-tile
  copy passed. It resumed a 100 kB partial span, refetched a corrupted cached
  LAZ (CRC mismatch), and verify caught a one-byte sample corruption.
- Strict v2 (`zlsim.py gate`, 3 tiles): **OK**. The nearest family is
  `swisstopo_swisssurface3d_alps_las_z_i32` at fdist 0.399, just under the
  STRONG threshold of 0.40 and far from the 0.15 clone threshold. Next is
  EarthScope barometric counts at 0.45. best_bf 5.65 with top op
  `zl.range_pack`, production gap -0.21 %, mode share 0.4 %.
- Full build (63 tiles, 2026-12-24): build 34 s with 192 processes; verify
  passed; `gate.py` PASS with no warnings. Strict v2 (`strict_v2.py gate`) on
  the full output: **OK**, no redundant series and no sibling clones. best_bf
  5.00 (`zl.range_pack`), production geomean 4.84, gap -0.45 %, mode share
  1.0 %. The nearest neighbour is EarthScope TA barometric pressure counts
  (fdist 0.282, d_bf 0.112). Next are EarthScope MT magnetic-field counts at
  0.285 and Binance trade counts at 0.320. `swisstopo_swisssurface3d_alps_las_z_i32`
  is at fdist 0.363. The clone threshold is fdist < 0.15 AND d_bf < 0.05.

## Caveats

- Width: codes in the selection need about 20 bits and are positive, so the
  top int32 byte is zero. int32 is the native LAS Z storage width, the same
  situation as the accepted swisstopo and NOAA USVI LAS Z recipes.
- Novelty: same quantity (a LAS Z code) as the swisstopo (airborne alpine),
  USVI (airborne topobathy) and MOSAiC (terrestrial) Z recipes, but a new
  platform regime. This is vehicle-borne road mobile mapping: dense road
  surface plus vertical facades, poles and vegetation, at mm scale and in the
  producer's binned order.
- Tile sizes are uneven, so the selection is a size band, not a random
  sample. It under-represents the densest urban tiles and the near-empty edge
  slivers.
- Pure-Python decode: about 100M points / (100k x JOBS) seconds for each of
  build and verify.
