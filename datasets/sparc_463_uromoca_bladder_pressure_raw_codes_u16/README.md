# SPARC 463 UroMOCA bladder-pressure raw codes (uint16)

Native integer pressure codes from the Damaser lab **UroMOCA** implanted
wireless bladder-pressure sensor. The BluMOCA receiver received them by radio
and its LabVIEW software logged them at about 10 rows/s, in the CSV column
`UroMOCA Pressure`. The source is SPARC / Pennsieve Discover dataset 463 v1,
*Wireless monitoring of porcine bladder and bowel function*
(DOI 10.26275/mame-wudp, CC BY 4.0). It covers 6 female Yucatan pigs (Pig8, 9,
10, 13, 14, 15) recorded in 2022-2023: ambulatory post-operative days,
urodynamic studies, gravity fills, bolus fills and bladder emptying.

One sample is one receiver recording CSV, stored as little-endian uint16.

## Source resolution (2026-12-21)

- `https://api.pennsieve.io/discover/datasets/463` gives version 1, license
  "Creative Commons Attribution", DOI 10.26275/mame-wudp, embargo false.
  `download.sh` re-checks these fields.
- An anonymous ListObjectsV2 on
  `sparc-prod-aod-discover-publish50-use1/463/files/primary/` returns 129 keys
  (not truncated): 63 CSVs (240,898,857 B), 40 `SD_Card.bin`, 25 `.txt` and
  1 `.xlsx`.
- The header line of each of the 63 CSVs was read with a 1 KB range GET. The
  `UroMOCA Pressure` column appears in 57 of them, under 6 header variants: see
  `LAYOUT_HEADERS` in `scripts/uromoca_common.py`.
  - 5 CSVs have only `Volume Infused,Reference Pressure` or
    `Time,Reference Pressure`. These are catheter-only urodynamics, so they are
    excluded and not downloaded.
  - 1 CSV (Pig10 bolus fill test 1, 2022-09-26) has no header. It is included
    only after a layout proof. All of its rows have 5 fields, and on at least
    99% of rows field 3 equals `0.05 * field2 - 800`, which is the 2022-era
    receiver calibration. The probe found 8635 of 8674 rows matching; every
    miss is a corrupted radio code. Field 2 is therefore the raw pressure code.
- `.../versions/1/files/browse` provides per-file `s3Version`, size and a
  composite `sha256`. That checksum is `base64(sha256(sha256(file)))-1`,
  confirmed on a downloaded file. `scripts/files.tsv` pins key, version, size,
  checksum and layout for all 63 CSVs.

## Scripts

- `download.sh` fetches the 58 included CSVs (238,880,590 B) through versioned
  URLs, plus the API record and README as license evidence. Then
  `scripts/validate_download.py` checks the size, the composite checksum and the
  exact header line of each file. Invalid files are deleted, so a re-run
  refetches them.
- `build.sh` runs `scripts/uromoca_build.py`. It locates `UroMOCA Pressure` by
  exact header name, never `UroMOCA Pressure Calib`, and calls `int()` on each
  value (asserting 0..65535). It then trims leading and trailing runs of 0,
  keeps interior 0 dropouts and glitch codes as recorded, and writes one `.bin`
  per CSV. Recordings are dropped if they have fewer than 1000 values after
  trimming, or if one value covers 80% or more of the sample. Dropped files are
  listed in `filtered/<id>/build_stats.json`.
- `verify.sh` runs `scripts/uromoca_verify.py`, which re-derives everything with
  a separate byte-level splitter and a struct decoder. It applies the same
  policy, compares bytes and index fields, and checks the manifest totals. It
  rejects degenerate samples (fewer than 32 distinct values or fewer than 2%
  value changes), leading or trailing zeros, and duplicate samples.

## Signal notes

- Physiological codes sit at about 13,800-16,100.
- The receiver holds the last value between radio packets, so 50-90% of deltas
  are 0 and the rest are mostly within ±1..±4. Slow drift, motion and detrusor
  events occur.
- A value of 0 means no reading. Corrupted packets occasionally produce codes
  of 60,000-65,535 or a few thousand. These are kept as recorded, because they
  are part of the native stream.

## Not included

- The other columns: calibrated pressure, conductance electrodes, ColoMOCA
  colon pressure and electrodes, reference catheter pressure, infused volume,
  timestamps.
- `SD_Card.bin` text logs, whose field semantics are undocumented.
- The derivative xlsx files.
- SPARC 473 and the feline datasets 132/533.
