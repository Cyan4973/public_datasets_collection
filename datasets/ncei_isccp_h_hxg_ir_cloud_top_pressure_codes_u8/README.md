# ncei_isccp_h_hxg_ir_cloud_top_pressure_codes_u8

Native uint8 standard counts of the ISCCP H-series **IR-retrieved cloud-top
(or clear-sky surface) pressure**, variable `iprs` of the HXG global merged
pixel-level product (NOAA Climate Data Record of Cloud Properties - ISCCP,
v01r00, 0.1 degree, 3-hourly). Each sample is one complete global
1800 x 3600 map: the 00:00 UTC file of the 1st day of every odd month,
2005-01 .. 2016-11 (72 files).

| | |
|---|---|
| Source | NOAA NCEI, `https://www.ncei.noaa.gov/data/international-satellite-cloud-climate-project-isccp-h-series-data/access/isccp/hxg/YYYYMM/` |
| Files | 72 pinned `ISCCP.HXG.v01r00.GLOBAL.YYYY.MM.01.0000.GPC.10KM.CS*.EQ0.10.nc` (`sources.tsv`: name, size, listing mtime) |
| Field | `iprs`: uint8, (lat, lon) = (1800, 3600), units `count`, `conversion_table = pretab`, `_FillValue = 255`, valid 0..254 |
| Code table | in-file `pretab` (256 x float32, pinned SHA-256 `a2048e32...`): 0 = 10 hPa, 5 hPa/count to 160 hPa, ~4 hPa/count to 1013 hPa (code 242), 3 hPa/count to 1025 hPa (code 246); 247..254 = -1000 (no value) |
| Output | 72 raw uint8 files of 6,480,000 values (row-major, rows south to north, columns eastward from 0 deg) = 466,560,000 bytes |
| Download | about 3.0 MB per file by HTTP byte ranges (about 220 MB total, instead of 2.70 GB of complete files) |
| License | NOAA CDR open data: "no restrictions are placed upon their use" (CDR Use Agreement 01B-29); every file has the global attribute `license = "No constraints on data access or use."` |

## Why byte ranges

Each HXG file is 31-46 MB and holds about 40 uint8 variables. Only `iprs` is
wanted, so `download.sh` fetches:

1. a 256 KiB head range: superblock, root group, link heap, every variable
   object header, the chunk B-trees and the `pretab` chunk (all metadata sits
   below about 165 KB in the probed files);
2. a 64 KiB tail range: the root-group global attribute heap (`id`,
   `product_version`, `isccp_year/month/day/gmt`, `license`);
3. the 4 `iprs` deflate chunks (900 x 1800 each, about 0.6-0.7 MB
   compressed), at the addresses read from the head's chunk B-tree
   (`scripts/isccp.py plan`).

If the metadata cannot be resolved from the head and tail, both are widened
to 1 MiB and then 4 MiB before failing. Every range response must be HTTP 206,
with a `Content-Range` total equal to the pinned size and `Last-Modified`
equal to the pinned listing time, so a replaced upstream file is detected.
Pieces are stored as `files/<YYYYMMDD>/r_<offset>_<length>.bin`. Build and
verify paste them into a zero-filled image of the pinned file size and parse
that with the repository's pure-stdlib HDF5 reader
(`datasets/cloudnet_juelich_target_classification_u8/scripts/h5lite.py`,
imported, not copied). It verifies the lookup3 checksum of every v2 metadata
block, so a missing metadata range fails loudly.

NCEI publishes no per-file checksums. Content integrity rests on:

- the HDF5 metadata checksums;
- the pinned `pretab` SHA-256;
- the zlib adler32 trailer of every chunk, which must inflate to exactly
  1,620,000 bytes.

After validation, `download.sh` records the SHA-256 of every piece in
`pieces.sha256`, and build and verify re-check it.

## Selection and homogeneity

- One variable (`iprs`), one product version (v01r00), one grid, one code
  table (byte-identical `pretab` in every file, checked), one UTC hour
  (00:00), 12 years of the multi-geostationary era (2005-2016). `iprs` is IR
  based, so it is retrieved day and night. Fixing the hour keeps the
  day/night terminator over the same longitudes anyway.
- Within the field, cloudy pixels carry the cloud-top pressure and clear
  pixels the surface pressure, as the product defines it. Count 242
  (1013 hPa, clear ocean) is about 18% of a map.
- Sibling variables of the same files (`vprs`, `itmp`, `icsprs`, `vtauic`,
  ...) are deliberately not emitted: same source file, not a new family.
- Size: 6.48 MB per map, so the screener's suggested ~288 maps would exceed
  the 1 GB cap. 72 maps (467 MB) keep the family comfortably above the
  ~100 MB downstream sub-sample while spanning all seasons and 12 years.

## Missing values

Fill 255 (no satellite coverage) is kept in place. Fill fraction is reported
per sample (`fill_fraction` in `samples.jsonl`; min/median/max in
`filtered/<id>/ingest_stats.json`). The probed 2011-01-01 map has 0.58% fill
(polar rows). Build and verify reject a sample if:

- fill exceeds 25%;
- more than 0.1% of its cells use the no-value codes 247..254;
- it has fewer than 100 distinct codes;
- one code covers 80% or more of it.

Duplicate samples are fatal. The family must use at least 200 distinct codes.

## Verification

`verify.sh` re-derives every sample independently of the build route:

- it re-checks `pieces.sha256`;
- it parses the `iprs` chunk index a second way (raw v1 B-tree leaf vs.
  h5lite descent);
- it inflates with a streamed decompressor and stitches row by row (build
  pastes chunk by chunk), then compares bytes;
- it recounts codes with a different counter, re-checks the policy and
  index fields, and checks that the manifest `sample_count` /
  `total_size_bytes` match the realized output.

`scripts/isccp.py selftest` covers stitch order (scrambled chunks, full
1800 x 3600 quadrant geometry), inflate-length, truncation and corruption
negatives, sparse-assembly overlap negatives, and the policy statistics.

## Files

- `discover.sh`: how `sources.tsv` was produced (72 monthly directory listings)
- `sources.tsv`: pinned file names, sizes, listing mtimes (SHA-256 pinned in `scripts/isccp.py`)
- `download.sh`, `build.sh`, `verify.sh`, `scripts/isccp.py`

Citation: William B. Rossow and NOAA CDR Program (2017): NOAA Climate Data
Record (CDR) of Cloud Properties - ISCCP, Version 1. NOAA NCEI.
doi:10.7289/V5QZ281S.
