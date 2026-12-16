# USGS North American Breeding Bird Survey, 50-stop counts (uint8, one sample per route)

The North American Breeding Bird Survey (BBS) is a long-running standardized
roadside survey. Each route is about 24.5 mi long with 50 stops spaced
0.5 mi apart. Once per breeding season, a trained observer does a 3-minute
point count at every stop and records how many individuals of each species
were detected within 0.25 mi. The USGS releases the full per-stop table each
year. This recipe uses the **2026 release (1966-2025)**:

- ScienceBase item `6a0b0b0ab66b0188da36aedd`, DOI <https://doi.org/10.5066/P144YU3S>, published 2026-05-28
- resource: `50-StopData.zip`, 68,998,320 bytes, provider MD5 `af3a5533a78a386760540f70d80cb240`,
  SHA-256 `eed5fc264a1af6074783685de96b433b1d5ce4a1f8e09528449dbd4f9ba03204` (pinned from the first download)
- license: **CC0-1.0**. The item `rights` field reads: *"This work is marked
  with the Creative Commons Zero v1.0 Universal (CC0-1.0) public domain
  dedication; https://creativecommons.org/publicdomain/zero/1.0/."*
  `download.sh` re-checks this text on every run.

## Material

One primary series, `bbs_stop_count_u8`, holding the native integer stop
counts `Stop1..Stop50` written unchanged as uint8.

- **Natural record / sample** = one BBS route (`CountryNum`, `StateNum`,
  `Route`). A sample holds every standard-run species record of that route
  (all years 1966-2025, all species), in source file order. It is written
  row-major as a `[records x 50]` matrix: 50 consecutive bytes are one
  species' counts at stops 1..50 during one run. One route is the survey's
  monitoring unit. A single species-run record (50 values) is far below the
  median floor, and grouping whole states would concatenate unrelated routes,
  so the route is the natural record used here. This follows the screener's
  guidance. A run (`RouteDataID`, about 2-4k values) would also be a valid
  boundary.
- **One generation process**: only `RPID == 101` (standard BBS protocol runs)
  is kept. Replicate, non-standard and other run types (RPID 102, 103, 104,
  203, 501, 502; about 0.6% of rows) are excluded.
- `RouteDataID`, `AOU` species codes, `Year`, `Route`, `StateNum` and
  `CountryNum` are IDs or calendar values. They are not emitted as series.
  Route identity, record and run counts, year span, source member, min/max
  and SHA-256 are recorded per sample in `samples.jsonl`.

### Distribution (realized on the 2026 release)

- 5,108 routes, 4,525,864 kept standard species-run records, 226,293,200
  values (226.3 MB). Median sample is 43,250 values, min 250, max 134,700.
  12 short-lived routes are under 1,000 values.
- Of 4,551,591 source rows, 24,637 (0.54%) are non-standard runs
  (RPID != 101) and are excluded.
- Strong zero inflation: 86.28% zeros, 8.66% ones, 3.01% twos, 0.92% threes.
  The one-value fill warning (>= 80%) is expected and genuine: species are
  listed for a run when seen at any stop, so most stops record 0 for that
  species. 248 distinct byte values occur.
- Observer round-number heaping: e.g. 10 occurs 113,539 times against 50,783
  for 9 and 26,705 for 11; 50 occurs 5,856 times against 195 (49) and 298 (51);
  100 occurs 1,808 times against 16 (99) and 23 (101). There are rare flock
  spikes up to 255.
- The source has no all-zero rows: a species-run record exists only when the
  species was detected.

### Over-range policy

Counts above 255 are very rare. In the 2026 release, 1,090 of 4,526,954
standard records (1,334 values) contain at least one. **The whole record
(50 values) is dropped** and logged in
`filtered/<id>/ingest_stats.json` (`dropped_records_over_255`,
`dropped_values_over_255`, per-record list). Values are never clipped.
`verify.sh` re-applies the policy independently and checks that the counts
match.

## Scripts

- `download.sh`: fetches the ScienceBase item JSON and validates id, title,
  CC0 rights, file size and MD5. It then GETs `50-StopData.zip` in one
  request. ScienceBase ignores `Range`, so `curl -C -` would fail with exit
  33. Each attempt therefore starts from a fresh `.part`, uses `--retry` and
  a `--speed-limit 1024 --speed-time 120` stall guard, and allows up to 5
  attempts. It checks size, MD5 and the pinned SHA-256. Finally it validates that the ZIP holds exactly `Fifty1..10.csv`,
  each with the expected 57-column header, and decodes every member fully so
  zipfile checks CRC32.
- `build.sh` → `scripts/build_bbs.py`: streams the CSVs out of the ZIP with
  the `csv` module. It enforces the header, 57 integer fields per row, unique
  `(RouteDataID, AOU)`, consistent `RouteDataID` metadata, and one CSV member
  per route. It applies the RPID and >255 policies and writes samples, the
  index and the ingest stats.
- `verify.sh` → `scripts/verify_bbs.py`: re-parses with an independent code
  path (plain line splitting, incremental per-route SHA-256) and rejects
  duplicated CSV rows. It compares every sample byte-for-byte via SHA-256,
  checks the index fields, the drop counts and the manifest
  `sample_count`/`total_size_bytes`, and rejects constant samples,
  fewer than 1,000 routes, a median under 1,000 values, or a degenerate value
  distribution.

Both parsers were first self-tested on the 2025 release ZIP (same schema;
a tampered sample was rejected), then run on the pinned 2026 ZIP: build,
independent verify (byte-identical, all 5,108 SHA-256s match) and the
autocollect gate all pass.

Pure standard-library Python; no extraction to disk (members are streamed
from the ZIP). Runtime is about 1 minute each for build and verify.
