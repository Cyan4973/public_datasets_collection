# RWTH Mobile2Mobile Android battery state of charge (uint8)

Android OS battery level (BatteryManager `EXTRA_LEVEL`, an integer percent 0-100)
of single-cell Li-ion phone batteries in real everyday use. The values were logged
about every 10-11 s by the opt-in "Battery data (CARL/ISEA)" feature of the RWTHapp.
RWTH Aachen (CARL / ISEA and IT Center) publishes them as **Battery Cell Field
Data of Multiple Mobile Android Devices**, DOI
[10.18154/RWTH-2025-00754](https://doi.org/10.18154/RWTH-2025-00754), in
time-disjoint period releases.

**Scope:** all of release 2026-04 (record 1002905, 33 devices), plus the first
204 of the 972 devices in release 2026-04-09 (record 1044735), taken in archive
order. The archive order is sorted-hash order. This is not the whole population
of release 2026-04-09.

One sample is one device's `state_of_charge` column within one release, with rows
sorted by timestamp, stored as raw `uint8`.

## Source and license

| release | record / DOI | period stated by the record (observed timestamps) | payload | devices used |
|---|---|---|---|---|
| `2026-04` | [1002905](https://publications.rwth-aachen.de/record/1002905), 10.18154/RWTH-2025-00754 | 14.01.2026-15.04.2026 (14.01.2026-31.03.2026 23:59Z) | `Dataset_from_Mobile_Battery_Data_Explorer_2026-04.zip`, 76,060,541 B, 33 deflated DuckDB parquet files | all 33 |
| `2026-04-09` | [1044735](https://publications.rwth-aachen.de/record/1044735), 10.18154/RWTH-2026-09770 | 16.04.2026-30.09.2026 (01.04.2026 00:00Z-30.09.2026 23:59Z) | `Dataset_from_Mobile_Battery_Data_Explorer_2026-04_2026-09.zip`, 7,184,974,670 B zip64, 972 STORED Arrow parquet files | first 204 in archive order |

- License: **CC BY 4.0** for both records.
  - Each record's MARC export (`/record/<n>/export/xm`) has field 915
    `Creative Commons Attribution CC BY 4.0 | LIC:(DE-HGF)CCBY4` and
    `OpenAccess`; record 1044735 also says `UNRESTRICTED`. `download.sh`
    re-checks the license code, the record DOI and the zip name in both.
  - Section 3 of each record's dataset PDF says "This data is openly licensed
    via CC BY 4.0".
- Citation, in the authors' required form with the period used: Laufen, H.,
  Falkenstein, T., Hempen, E., Giesen, J., Steffens, M., Vogler, M., Fries, D.,
  Barbers, E., Berger, F., Decker, B., Sonnet, M., Stahl, G., Sauer, D.U.:
  *Battery Cell Field Data of Multiple Mobile Android Devices* (2026). Data from
  14.01.2026 to 30.09.2026. DOI: 10.18154/RWTH-2025-00754. The second period
  release is record DOI 10.18154/RWTH-2026-09770.

### Access note (cookie, not authentication)

When a request has no cookie, `publications.rwth-aachen.de` returns a 164-byte
JavaScript "fast-challenge" page (HTTP 206, `bytes 0-0/164`). The page's script
does only one thing: it sets the static cookie `APP_INIT=1` and reloads. Every
visitor's browser gets the same value. No account, token, credential or captcha
is involved. `download.sh` sends that cookie with `curl -b 'APP_INIT=1'`.
Byte-range requests work with the same cookie.

## Pipeline

1. `download.sh`
   - Release 2026-04: fetches the whole zip resumably into a `.part` file, using
     `curl -fL -C - --retry 10 --speed-limit 1024 --speed-time 120`. The zip is
     accepted only if all of these pass:
     - exact size and `PK\x03\x04` magic
     - full-file sha256 (`73b542c3…69e5`) and the central-directory sha256
     - the exact 33-member table in `members.tsv` (names, sizes, CRC32)
     - every member's CRC32, recomputed, and its `PAR1` header
   - Release 2026-04-09. The whole 7.18 GB zip is never downloaded, because it
     exceeds the byte cap.
     - Range-fetches the zip tail: bytes 7,184,882,832 to the end, 91,838 bytes,
       covering the central directory, zip64 EOCD, locator and EOCD.
       - It requires HTTP 206 and a Content-Range total of 7,184,974,670.
       - It checks the tail's pinned sha256 (`629e9370…9478`).
     - `rwth_soc.py r2-plan` parses the zip64 central directory: 972 STORED
       entries, in sorted-name order with increasing offsets, laid out
       contiguously.
     - It then applies the selection rule: **every member whose local header +
       data + data descriptor ends at or below byte offset 1,500,000,000**.
       - That is 204 members, from `0063712b…` to `3659e714…`. The next member
         would end at 1,511,677,455.
       - The result must equal the pinned table `members_r2.tsv` (name,
         local-header offset, size, CRC32).
       - Hash order is effectively random, so the prefix is an unbiased device
         sample.
     - Fetches each selected member's byte range with one request.
       - Each request uses `--retry 10 --speed-limit 1024 --speed-time 120`, up
         to 5 attempts, and must return HTTP 206.
       - `--max-filesize` stops a server that ignores Range from sending the
         whole file.
       - The download resumes at member granularity.
     - `rwth_soc.py r2-extract` validates each segment, then stores the member as
       `r2026-04-09/<hash>.parquet`. The checks:
       - the local-header name and STORED method
       - zip64 data-descriptor CRC and sizes equal to the central directory
       - a recomputed CRC32
       - `PAR1` at head and tail

     Total downloaded: 1,581,650,934 bytes across the recipe's `.data` directories (driver run 2026-12-25).
2. `build.sh`
   - Runs the synthetic self-test of the decoder and the policy
     (`scripts/selftest_minipq.py`). It covers both release layouts, codecs 0, 2
     and 6, page versions v1 and v2, dictionary and plain pages, multiple row
     groups, and every policy branch.
   - Decodes `timestamp` and `state_of_charge` of every member with
     `scripts/minipq.py`. That is the corpus's pure-stdlib parquet reader, with
     ZSTD added via Python 3.14 `compression.zstd`.
   - Applies the policy below and stable-sorts the rows on timestamp.
   - Writes `samples/<id>/state_of_charge_u8/r<release>__<hash>.bin`. Device
     hashes recur across releases (e.g. `e16e53d6`, `21db317b`, `6f05cbd5`), so
     the release prefix keeps the samples apart.
   - Writes the index (with `release`, `source_timestamp_unit`, `source_rows` and
     the dropped-row counts) and `filtered/<id>/build_stats.json`.
3. `verify.sh` (`scripts/verify_soc.py`) re-derives every sample without the
   build code:
   - It re-checks both pinned inputs: the release-1 zip size and member list,
     and each release-2 parquet's size and recomputed CRC32.
   - It walks each footer itself and checks the release's schema.
   - For each row group, it cross-checks the decoded values against the writer's
     statistics: SOC min, max and null count, and timestamp min and max.
   - It re-implements the policy independently, then compares bytes, index
     fields and the manifest totals, and enforces the floors.
   - It prints the distribution of most-common-value shares.

## Source encodings and policy

| | release 2026-04 | release 2026-04-09 |
|---|---|---|
| writer | DuckDB v1.5.0, one row group | parquet-cpp-arrow 25.0.0, many row groups (15,839 over the 204 files) |
| `state_of_charge` | INT64 | nullable DOUBLE, whole numbers |
| `timestamp` | INT64 TIMESTAMP(NANOS) | INT64 TIMESTAMP(MICROS), required |
| `kind` | absent | string; footer statistics `min == max == 'cycling'`, null_count 0, in all 15,839 row groups |

**Release boundary.** The stated periods and the data differ. Release-1
timestamps end at 2026-03-31 23:59Z, and release-2 timestamps start at
2026-04-01 00:00:01Z. The releases are therefore time-disjoint at
2026-04-01T00:00:00Z. Build and verify assert that every release-1 row is
before this instant and every release-2 row is at or after it; a violation is
fatal. 22 of the 33 release-1 devices recur in release 2, and 6 of them fall in
the selected 204. The boundary proves that no (device, timestamp) row is
emitted twice.

The timestamp unit is read from the parquet logical type. A unit or SOC physical
type that differs from the release's pinned layout is fatal. The index fields
`first_timestamp_ns` and `last_timestamp_ns` are converted to ns.

The same row policy applies to both releases, and `verify.sh` re-applies it:

- **Missing rows are dropped and counted.** A row is missing when
  `state_of_charge` is null or equals the Android "unknown" sentinel
  `Integer.MIN_VALUE`, which is −2147483648 (−2147483648.0 as a DOUBLE).
  Dropped rows are counted per sample in the index fields `dropped_null_rows`
  and `dropped_sentinel_rows`.
  - If missing rows exceed 1% of a device's rows, the device is excluded.
  - The footer survey of the 204 selected release-2 files found 2 devices with
    one null SOC row each and 2 devices with the sentinel in their statistics.
    Decoding two of them showed exactly one affected row each.
- **Any other value that is not an exact integer in 0..100 excludes the device.**
  NaN is included in this rule.
- **Duplicates:**
  - Exact duplicate `(timestamp, soc)` rows are dropped, keeping the first, and
    counted in `dropped_duplicate_rows`.
  - A timestamp with two different SOC values excludes the device.
- **Release 2: `kind` must be provably 'cycling'.** Its footer statistics must
  show min == max == 'cycling' with null_count 0 in every row group; otherwise
  the device is excluded. Kinds are never mixed.
- **Device rule, both releases:** a device is excluded if it has fewer than
  1,000 remaining rows or a single distinct SOC value. Excluded devices are
  logged with their reason in `build_stats.json`.

## Realized scope

Release 2026-04: 29 kept and 4 excluded devices (43, 110, 408 and 468 rows),
7,406,905 values. Nothing was dropped and no timestamps were duplicated.

Release 2026-04-09: 197 kept and 7 excluded devices out of 204. All 7 were
excluded for having fewer than 1,000 rows (40, 157, 194, 338, 574, 713 and 968
rows). The release contributes 122,381,670 values out of 122,384,658 source rows.
Four rows were dropped, one in each of four devices: 2 null and 2 sentinel
(−2147483648). There were no duplicates, and no device was excluded for its
`kind`, an invalid value or a conflicting timestamp.

Total: **226 samples, 129,788,575 bytes** (uint8, one byte per value).

- Values per sample range from 1,311 to 1,538,026: q10 14,197, median 437,099,
  q90 1,225,956.
- The most-common-value share ranges from 0.017 to 0.900: median 0.152, q90
  0.474.
- 4 samples have a most-common-value share of 0.8 or more. All of them are
  natural plateaus:
  - `r2026-04__389c1b70` (100%, share 0.90, 5,025 rows)
  - `r2026-04__469f71d3` (100%, share 0.82, range 97-100, 4,762 rows)
  - `r2026-04-09__32195f5e` (81%, share 0.83)
  - `r2026-04-09__3602050c` (100%, share 0.85)

## Material notes

- The signal is a bounded staircase: discharge ramps, charge ramps, and plateaus
  at a charge limit (often 80%) or at 100% while the phone stays on the charger.
  Consecutive deltas are mostly zero.
- On the full 226-sample build (2026-12-25), Strict v2 gave verdict OK:
  - own ratio 39.7x (production geomean 30.8x), with `zl.delta_int` as the top
    op
  - nearest families: NBM ceiling-below-3000-ft probability pct u8 (fdist 0.29,
    d_bf 1.90) and gnomAD v2.1 exome median coverage depth u8 (fdist 0.33).
    Neither is a clone.
  - no redundant series, sibling clones, fill warnings or interleave warnings
- The earlier release-1-only build (29 samples) also gave OK: 49.8x, nearest
  air temperature / dew point degF i8 (fdist 0.32).
- **High-fill devices are kept.** Some devices sit at one level for most of
  their log, which is natural charging behaviour. Dropping them would be
  cherry-picking. `verify.sh` prints the share quantiles and the top 10 shares.
- Only `state_of_charge` is emitted. These columns are left out:
  - `plugged`, `status` and `health` are enum flags.
  - `temperature_cell`, `voltage_cell`, `current`, `current_avg`,
    `charge_counter`, `cycle_count` and `nominal_capacity` are other quantities,
    not 8-bit.
  - `cell_id`, `manufacturer`, `model` and the OS fields are identifiers or
    metadata.
- Privacy: the source has no location, account or user identifiers. The opaque
  device-file hash appears only in the sample file name and in the index fields
  `sample_id` and `source_member`.
