# usdot_spmd_das1_mobileye_lane_distance_left_i16

Forward-camera **lane tracking** from the USDOT ITS JPO **Safety Pilot Model
Deployment (SPMD)**, Ann Arbor, Michigan, October 2012 to April 2013. The
UMTRI **Data Acquisition System 1 (DAS1)** on the instrumented light vehicles
logged a Mobileye-class forward lane tracker at 10 Hz into the `DataLane`
table. This recipe emits one primary series:

| series | source field | unit | range |
|---|---|---|---|
| `lane_distance_left_i16` | `DataLane.LaneDistanceLeft` | 1/256 m (code = metres x 256) | nominal -2559..2559; realized -2559..2621 |

There is one sample per `(Device, Trip)`: all the trip's tracker frames,
sorted by `Time` (centiseconds since trip start, 10 cs steps), written as
little-endian `int16`.

## Source and licence

- Portal: <https://data.transportation.gov/d/deww-aa3r> ("Safety Pilot Model
  Deployment Data"). The data is one attached blob, `SPMD.zip`:
  117,346,016,961 bytes, ZIP64, 46 members, each a nested `.csv.zip`.
- Licence: the archive ships its own licence text, in member
  `SPMD/copyright_and_version document.zip` ->
  `license and copyright(two months safety pilot).txt`:

  > Data Set: "Data Acquisition System 1"
  > Original Data Source: University of Michigan Transportation Research Institute (UMTRI)
  > Copyright owner: UMTRI
  > License: Creative Commons Attribution-ShareAlike 3.0 Unported license (http://creativecommons.org/licenses/by-sa/3.0/legalcode)

  download.sh fetches that member (1,183 bytes), inflates it and fails unless
  the block above is present verbatim. The Socrata view has no `licenseId`.
  Its Common Core metadata says `Rights: public`, with the Federal Highway
  Administration as publisher.
- Attribution / citation: Safety Pilot Model Deployment. (2014). *Safety
  Pilot Model Deployment Data.* [Dataset]. Provided by ITS DataHub through
  Data.transportation.gov. doi:10.21949/1504482. DAS1 copyright: UMTRI.
- Share-alike: redistributed adaptations, including these sample files, must
  carry CC BY-SA 3.0 or a compatible licence.

## Download (only 469 MB of the 117 GB archive)

All offsets were resolved from the ZIP64 central directory on 2026-12-21 and
are pinned in `scripts/pins.py`:

| range | content | bytes |
|---|---|---|
| 117346011940..end | central directory, ZIP64 EOCD, locator, EOCD | 5,021 |
| 72497398044..72497399226 | licence member | 1,183 |
| 77108188316..77576964329 | `SPMD/DataLane.csv.zip`: local header + deflate data + data descriptor | 468,776,014 |

- download.sh re-fetches the central directory on every run and fails if
  any of these changed: entry count, CD offset/size, either member's
  offset/size/CRC32/method/flags, or the next member's offset.
- The DataLane member is validated by a full streaming double inflate that
  writes nothing to disk:
  - outer CRC32 `0xf6c62834`, 543,415,057 bytes
  - data descriptor
  - the inner zip has exactly one member, `DataLane.csv`, CRC32 `0xa474e248`,
    4,067,271,933 bytes
  - CSV header
- **Resume caveat**: never combine curl's `-C -` with `-r`. With curl 7.76,
  `-C -` replaces the explicit range with `bytes=<have>-` and starts pulling
  the whole 117 GB object (seen during probing). download.sh resumes by hand
  instead: each attempt requests the exact remaining range `[first+have ..
  last]`, and the chunk is appended only for an HTTP 206 whose Content-Range
  matches. It uses `--speed-limit 1024 --speed-time 120` and no `--max-time`.

## Build

1. Inflate both zip layers as a stream (zlib raw deflate, `wbits=-15`, twice),
   with the same CRC/size checks as download.
2. Parse every CSV row. Convert with `k = round(LaneDistanceLeft * 256)`, and
   assert `|k/256 - x| < 2e-6`; off-lattice values are fatal. The code must fit
   int16 (fatal otherwise). Codes outside the nominal tracker range
   -2559..2559 are kept native and counted (`rows_outside_nominal_range`): the
   full table has exactly one, `17103,832,469000,10.238281` (code 2621). An empty value drops that row only (counted).
3. Group by `(Device, Trip)`. Rows arrive in out-of-order chunks interleaved
   across trips (e.g. 44 trips in 3,275 runs within the first 261k rows), so
   each trip is **sorted by Time**, never kept in arrival order.
4. Remove duplicates. If two rows share a Time and their full text is
   identical, only the first is kept (counted). If a trip has two
   *different* rows at the same Time, the whole trip is dropped (counted).
5. Drop a trip whole, never merging it with others, if any of these holds:
   fewer than 1000 values; hold code -480 in at least 80 % of values; a most
   common code in at least 80 %; fewer than 64 distinct codes. Shares are
   compared in exact integers.
6. Write `samples/<id>/lane_distance_left_i16/devDDDDD_tripTTTTT.bin` (int16
   LE) and `index/<id>/samples.jsonl`, plus `filtered/<id>/build_stats.json`
   with every count. Index rows add stored-int16 `min`/`max`, `sha256`,
   `device`, `trip`, first/last Time, the number of Time steps that are not
   10 cs (gaps are kept, not filled) and `hold_share`.

## Verify

`verify.sh` re-derives everything from the member without using build.py:

- exact integer decimal lattice arithmetic (Decimal for E-notation prints),
  where build uses a float round
- grouping on the raw `Device,Trip` text prefix
- set-based duplicate removal
- its own drop-rule code

It then requires byte-identical samples and agreement with `build_stats.json`.
It also checks:

- index fields, SHA-256 and stored min/max
- code range and the drop rules for every sample, so no degenerate or constant
  samples
- no stray files
- the manifest `sample_count` and `total_size_bytes`

`--quick` skips the re-derivation. Both build.sh and verify.sh first run
`scripts/selftest.py`, which builds a synthetic SPMD-like nested member and
checks that the reader, build and verify agree on these cases:

- out-of-order chunks
- exact and conflicting duplicates
- an empty value and E-notation prints
- short, hold-dominated and low-distinct trips
- detection of a corrupted byte
- every lattice code -2559..2559, plus +-2621 and 2600

## Notes and caveats

- **Hold code**: -480 (-1.875 m) is the tracker's default while the left
  marking is not tracked. In the probe it was about 15-17 % of all values and
  0-63 % per trip. It is native and kept; only trips with at least 80 % hold
  are dropped.
- **Not emitted**:
  - `LaneDistanceRight` is the mirrored sibling from the same tracker (one
    representative series per symmetric pair).
  - `LaneHeading` is a different quantity and not on a clean integer lattice
    (prints like `-9.5000006E-3`).
  - `LaneQualityLeft` / `LaneQualityRight` are small flags.
- **Zero-dominated trips**: all 433 trips removed by the "most common code
  >= 80 %" rule are dominated by code 0 (exactly 0.0 m). That is a second
  no-output state of the tracker, distinct from the -480 hold. Kept trips
  keep their native zeros.
- **Realized scope** (build_stats.json, 2026-12-21):
  - DataLane: 86,283,013 rows; 8,008 Device x Trip groups; 0 empty values,
    0 exact duplicates, 0 conflicting duplicate Times
  - dropped: 1,203 short trips (494,829 values); 204 hold-dominated
    (1,216,138); 433 zero-dominated (15,696,526); 2 with fewer than 64
    distinct codes (3,853)
  - kept: **6,166 samples from 92 devices, 68,871,667 values, 137,743,334
    bytes**; 1,000 to 282,916 values per sample, median 6,215
  - every code from -2559 to 2559 occurs, plus the single 2621, so 5,120
    distinct codes
  - share of -480 hold in kept output: 20.8 %. Per trip the median is 11.8 %,
    p95 47 % and max 79.7 %; 247 kept trips are at least 50 % hold
  - only 1 Time step across all kept trips is not 10 cs
- **Volume**: build holds about 10 bytes per row in `array` buffers (about
  0.9 GB of RAM). Build takes about 3 min and verify about 5.5 min.
