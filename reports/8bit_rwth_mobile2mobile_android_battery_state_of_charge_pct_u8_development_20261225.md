# RWTH Mobile2Mobile Android battery state of charge uint8 development

## Outcome

Accepted `rwth_mobile2mobile_android_battery_state_of_charge_pct_u8`.

- **What it is:** the corpus's first battery state-of-charge family at any width. Each value is the Android OS battery level (`BatteryManager` `EXTRA_LEVEL`, a whole percent from 0 to 100) of a single-cell Li-ion phone battery in everyday use, logged about every 10 s by the opt-in "Battery data (CARL/ISEA)" feature of the RWTHapp.
- **Novelty:** a new quantity within the battery modality. The corpus already holds battery voltage, cycler current, charge throughput, EIS, pack temperature and BMS cell-voltage frames, but no state of charge locally or downstream.
- **History:** cycle 1 judged the release-1-only build (29 samples, 7.4 MB) undersized and asked for a bounded subset of the second period release. That repair is implemented here.

## Source and rights

| release | record / DOI | payload | used |
|---|---|---|---|
| 2026-04 | 1002905, 10.18154/RWTH-2025-00754 | 76,060,541 B deflated zip, 33 DuckDB parquet files, pinned by full sha256 `73b542c3…69e5`, central-directory sha256 and per-member CRC32 | all 33 members |
| 2026-04-09 | 1044735, 10.18154/RWTH-2026-09770 | 7,184,974,670 B zip64, 972 STORED Arrow parquet files | the pinned archive-order (sorted-hash) prefix of 204 members ending at or below byte 1,500,000,000, fetched by range requests |

How release 2 is pinned:
- `download.sh` checks the zip tail's sha256 (`629e9370…9478`).
- `members_r2.tsv` pins each selected member's name, offset, size and CRC32.
- Every member's CRC32 is recomputed and its `PAR1` magic checked.

License: CC BY 4.0.
- Both MARC exports carry field 915 `Creative Commons Attribution CC BY 4.0 | LIC:(DE-HGF)CCBY4` and OpenAccess, and their field 856 marks the exact zips as OpenAccess.
- Page 3 of the record 1044735 dataset PDF says "This data is openly licensed via CC BY 4.0".
- The authors' citation form, with the period used, is in `manifest.license.citation`.

Access: the server returns a JS interstitial (`/fast-challenge/index.js`). It only waits and then sets the static cookie `APP_INIT=1` for every visitor. `download.sh` sends that cookie. There are no credentials, accounts or captcha (precedent: the static license cookie accepted in `icos_chdav`).

## Shape and conversion

- **Natural record:** one device's parquet log within one period release. Sample names are `r<release>__<hash>.bin`, because device hashes recur across releases.
- **Conversion:**
  - Release 1: `state_of_charge` INT64 to u8.
  - Release 2: nullable DOUBLE holding exact integers to u8.
  - Every value is asserted to be an integer in 0..100.
  - Rows are stable-sorted on the unique timestamp (NANOS in release 1, MICROS in release 2, both read from the logical type).
- **Row policy:**
  - Null and `Integer.MIN_VALUE` sentinel rows are dropped and counted.
  - Over 1 % such rows, any invalid value, a conflicting duplicate timestamp, a release-2 `kind` not proven 'cycling' per row group, fewer than 1,000 rows, or a constant series excludes the device.
- **Release boundary:** release-1 data ends 2026-03-31 23:59Z and release-2 data starts 2026-04-01 00:00:01Z. Both build and verify treat a crossing as fatal, so the 6 devices present in both releases never emit a row twice.
- **Not emitted:** temperature, voltage, current, charge counter, the plugged/status/health enums, and the cell_id, manufacturer and model identifiers.

## Accepted output

- Release 2026-04:
  - 33 members, 29 kept.
  - 4 excluded for fewer than 1,000 rows (43, 110, 408 and 468 rows).
  - 7,406,905 values.
- Release 2026-04-09:
  - 204 members, 197 kept.
  - 7 excluded for fewer than 1,000 rows (40 to 968 rows).
  - 122,381,670 values, from 122,384,658 source rows.
  - 2 null and 2 sentinel rows dropped, one in each of four devices; 0 duplicates.
- Primary samples: 226. Primary values and bytes: 129,788,575 uint8.
- Values per sample: minimum 1,311, median 437,099, maximum 1,538,026.
- Most-common-value share per sample: median 0.152, q90 0.474, maximum 0.900. 4 samples are at or above 0.8, all natural on-charger plateaus.
- Download: 1,581,650,934 bytes.
- Strict v2: OK.
  - best_bf 39.7x, top op `zl.delta_int`, gap -1.94 %.
  - Nearest family: `noaa_nbm_conus_ceiling_below_3000ft_probability_pct_u8` at fdist 0.29 (d_bf 1.90, c_top3 1.91), not a clone.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Mechanics:** `gate.py` PASS, no warnings.
- **Reproducibility:**
  - I re-ran `verify.sh`; it passed in 3 min 29 s with exact totals.
  - `build.sh` and `verify.sh` contain no network calls.
  - `minipq.py` diffed against the accepted `hf_unitree` reader: the only addition is ZSTD/GZIP page decompression.
- **Bytes:** I read all 226 samples with stdlib Python.
  - Values cover all of 0..100 (101 distinct), with peaks at 100 and 80.
  - Deltas: 97.68 % zero and about 1.1 % each for +1 and -1.
  - No duplicate sample hashes.
  - The lowest zero-delta device (0.498) is an hourly doze logger, which is natural.
  - Timestamps decoded for 13 devices across both releases show a median step of 10-11 s, with doze gaps of 300 s and 3,600 s, so cadence is homogeneous.
- **Rights:** I parsed both local MARC records, fetched and read the release-2 dataset PDF (CC BY 4.0 statement on page 3), and read the challenge script.
- **Novelty:**
  - `novelty.py --url` crashes (IPv6 parse bug), so I grepped for the hosts and DOIs by hand.
  - `--terms`, `--vocabulary` and `--type/--instrument/--archive` show no SOC family anywhere.
  - Local manifests that hold SOC columns do not emit them.
  - The downstream u8 and 8bit trees have no battery family.
- **Volume:** release 2 is a disclosed, pinned, effectively random partial subset, bounded by the byte cap (rule 7). 130 MB kept is above the about 100 MB downstream selection.
