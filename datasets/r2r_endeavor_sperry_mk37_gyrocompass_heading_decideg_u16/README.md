# R2R R/V Endeavor Sperry MK-37 gyrocompass true heading (uint16)

This recipe collects the native true heading of gyrocompass #1 (a Sperry
MK-37) aboard R/V Endeavor (URI), as logged by the NOAA Shipboard Computer
System (SCS) in the raw gyrocompass filesets of the Rolling Deck to
Repository (R2R). Each SCS log file `data/Gyro1-HDT_YYYYMMDD-hhmmss.Raw`
becomes one little-endian `uint16` sample. A full UTC day holds about
1.05 million values at about 12 Hz.

## Material

- Instrument: Sperry MK-37 marine gyrocompass #1 on R/V Endeavor. R2R
  format 100167, "NOAA SCS NMEA0183 HDT format", process type raw.
- Line format (CRLF):
  `08/16/2023,00:00:00.352,$HEHDT,157.9,T*25`, holding the SCS date and time,
  then the NMEA HDT sentence (heading in degrees true, always printed with
  exactly one decimal) and its XOR checksum.
- Primary series `gyro1_true_heading_decideg_u16`: heading x 10 as an exact
  integer code 0..3599. Underway, the series is a slowly drifting plateau
  with wave-induced yaw jitter (deltas of 0, ±1, ±2, ±3 codes dominate at
  12 Hz). Turns give ramps and steps, and a heading near north wraps between
  0 and 3599. In port it holds within a few codes of the berth heading
  (probe: 1572-1599 for a full day alongside).
- No auxiliary series. The Gyro2 fileset of each cruise is a second MK-37
  measuring the same heading. It is a sibling clone and is not collected.

## Scope and selection

- The R2R fileset API (`/api/fileset/?device_type=gyro`, 4,053 filesets on
  2026-12-21) lists 520 Endeavor "Sperry MK-37" raw filesets in format
  100167 (260 cruises, 2008-2025), two per cruise (Gyro1 and Gyro2). The
  license varies per bag, and 2015-era bags such as EN551 are
  CC BY-NC-SA 3.0. Every bag pinned here reads "Creative Commons - Public
  Domain Mark 1.0".
- 15 cruises are hand-pinned (`scripts/discover.py`, `CRUISES`), one to
  three per year from 2017 to 2024: EN599, EN613, EN619, EN637, EN643,
  EN650, EN659, EN662, EN664, EN675, EN682, EN696, EN703, EN707 and EN726.
  They are mostly port-to-port transits (Narragansett, Gulfport, Barbados,
  Port Everglades, Bermuda, Morehead City), which have long legs, turns and
  some port time, plus one Gulf of Maine station survey (EN707). The choice
  avoids port-dominated bags: each pinned bag logs only 0-2 days outside its
  depart..arrive dates (`sources.tsv`, `days_outside_cruise`). EN724, for
  example, logs 5 of its 8 days before departure and is skipped. Format-100052
  bags (EN591, EN593) are excluded.
- That is 15 bags, 121 log files, 4.88 GB of ASCII and 515,269,806 bytes of
  tar.gz. The realized primary output is 119 samples, 114,071,861 values,
  228,143,722 bytes (median 1,044,131 values per daily file). Two EN675
  logger-restart fragments (900 and 395 lines) are dropped for having fewer
  than 1,000 values. Across all 114,073,157 parsed lines exactly one line
  was rejected (malformed); there were 0 checksum failures, 0 bad-decimal
  lines, 0 printed 360.0 values, 1,449,022 duplicate timestamps (kept) and
  6 backward time steps (kept).
- Character of the realized days: the median day uses 824 distinct 0.1-degree
  codes (min 24, max 3496). 21 of the 119 samples use fewer than 100 distinct
  codes. These are berth or alongside days (mostly first or last days of a
  bag) and three short restart fragments. They are kept as natural records:
  none is constant, and they are a minority of the output.
- `sources.tsv` pins each bag: cruise, fileset, service URL, resolved Globus
  URL, Content-Length, cruise dates and license. `files.tsv` pins each
  payload member's size and md5 from the bag's own `file-info.txt` and
  `manifest-md5.txt`. `discover.sh` together with `scripts/discover.py`
  regenerates both lists from the API, 64 KB heads of both filesets per
  cruise, and HEAD requests.

## Scripts

- `download.sh`: for each pinned bag it first range-GETs 64 KB and checks
  `bag-info.txt`: the license must be PDM 1.0 or CC0, the model Sperry MK-37,
  the format 100167, the process type raw, the device type gyrocompass, and
  the cruise and fileset must match. `file-info.txt` must also equal the
  pinned rows. Only then does it fetch the bag with resumable curl (`-C -`,
  stall-based `--speed-limit/--speed-time`, no max-time), and it checks the
  exact size. Finally it streams every bag (`tarfile` `r|gz`) and checks the
  tag-manifest md5s and the exact payload member set, sizes and md5s.
- `build.sh` (`scripts/gyro_build.py`): streams each bag without extracting
  anything and re-checks `bag-info.txt` and every member's md5. It then
  parses each line with a strict regex and verifies the NMEA checksum. The
  heading must be 1-3 digits, `.` and exactly one digit, then the `T` flag,
  and the code is `whole*10 + decimal`. A printed `360.0` is stored as 0 and
  counted, and codes above 3600 are rejected. The output is
  `samples/<id>/gyro1_true_heading_decideg_u16/<cruise>_<stamp>.u16`. A
  whole file is dropped, never clipped, when it has fewer than 1,000 valid
  values, more than 1% rejected lines, or a constant heading. Per-file
  counts (rejections by category, wraps, duplicate and backward timestamps,
  lines dated off the file date) go to `filtered/<id>/file_decisions.tsv`,
  and drops go to `dropped_files.tsv`. Totals go to `build_stats.json`.
- `verify.sh` (`scripts/gyro_verify.py`): re-reads the bags and re-parses
  them with an independent byte-splitting parser that uses no regex. It
  computes the checksum with `functools.reduce` and re-applies the same
  rules. Then it checks the sample bytes, the index fields (sha256, and
  min/max from the stored dtype), the manifest
  `sample_count`/`total_size_bytes`, and the floors, and it rejects constant,
  near-constant, out-of-lattice (>3599) and duplicate samples.

All scripts honour `DATA_DIR` (default `.data`, relative to the repo root or
absolute) and log to `$DATA_DIR/logs/<id>/`.

## Author-phase probes (2026-12-21)

- Range reads of the first 6-11 MB of the EN659, EN613 and EN707 Gyro1 bags
  gave 5 complete days. All lines passed the checksum and the one-decimal
  rules (0 rejected). The build and verify parsers produced identical arrays
  on all 6 members. The 2023 EN707 days have about 50,000 duplicate
  timestamps per day, which are kept.
- An early Strict v2 gate on those 5 days (`zlsim.py gate` on a scratch
  manifest) returned STRONG: nearest fdist 0.216, own best ratio 5.08, top
  operation `zl.range_pack`, production gap -11.9%, mode share 0.14.
- `novelty.py --terms gyro gyrocompass heading hehdt compass yaw` finds no
  vessel heading or gyrocompass family. The nearest are
  `usdot_amcd_bsm_heading_speed_codes_u16` (car J2735 GNSS heading,
  0.0125-degree lattice) and AIS heading floats. The other R2R recipes are
  different devices (gravimeter u16, winch tension i16, magnetometer f64).

## Notes and risks

- The two MK-37s per cruise are near-identical, so only Gyro1 is collected,
  and one vessel, one gyro and one format are used. Other R2R vessels'
  gyros (Yokogawa, Meridian, Navigat, other loggers) are separate regimes
  and are not mixed in.
- Port days and underway days are two regimes of one sensor stream from the
  same instrument and logger. The selection keeps underway days in the
  majority.
- Citation: one DOI per fileset (`doi:10.7284/<fileset_id>`), Rolling Deck to
  Repository (R2R) Program.
