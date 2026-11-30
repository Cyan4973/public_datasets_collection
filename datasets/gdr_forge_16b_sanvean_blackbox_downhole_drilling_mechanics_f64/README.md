# Utah FORGE 16B(78)-32 at-bit drilling mechanics (Sanvean + NOV BlackBox HF), float64

Downhole drilling-dynamics telemetry from the Utah FORGE enhanced geothermal
system production well 16B(78)-32, drilled through hot crystalline granite in
May 2023. Sanvean Technologies merged its bit-sensor data with National
Oilwell Varco's BlackBox HF downhole recorder (bit box / motor top sub) and
the rig EDR on a merged clock and exported one CSV per bit run (BHA
deployment). The BlackBox HF records are 1 Hz on a fixed millisecond phase;
the merge also inserts EDR-clock rows in which the BBHF cells are linear
interpolations of the neighbouring native records. Only the native records
are kept (see "Native 1 Hz lattice").

This recipe keeps ten **downhole BlackBox HF (BBHF_*) channels** only, one
series per quantity, and writes one float64 sample per bit run per channel.

| series | CSV column | quantity |
|---|---|---|
| `bbhf_dwob_mean_uncorr_f64` | `BBHF_DWOB_mean_uncorr` | downhole weight on bit, raw strain bridge, 1 s mean |
| `bbhf_tob_mean_f64` | `BBHF_TOB_mean` | torque on bit, raw strain bridge, 1 s mean |
| `bbhf_gyro_rpm_mean_f64` | `BBHF_Gyro_mean` | bit-box gyro RPM, 1 s mean |
| `bbhf_internal_pressure_mean_f64` | `BBHF_IP_mean` | bore pressure (au), 1 s mean |
| `bbhf_annular_pressure_mean_f64` | `BBHF_AP_mean` | annulus pressure (au), 1 s mean |
| `bbhf_temperature_mean_f64` | `BBHF_Temp_mean` | tool temperature (C), 1 s mean |
| `bbhf_lateral_accel_mean_f64` | `BBHF_Lateral_Mean` | lateral acceleration (g), 1 s mean |
| `bbhf_lateral_accel_sdev_f64` | `BBHF_Lateral_Sdev` | lateral acceleration (g), 1 s std dev |
| `bbhf_axial_accel_mean_f64` | `BBHF_Accel_Z_Mean` | axial acceleration (g), 1 s mean |
| `bbhf_axial_accel_sdev_f64` | `BBHF_Accel_Z_Sdev` | axial acceleration (g), 1 s std dev |

## Source and license

- GDR submission 1561, "Utah FORGE: Sanvean Technologies Drilling Data from
  Well 16B(78)-32", Clifton Barker (Sanvean Technologies), published
  2023-10-26, DOI [10.15121/2205632](https://doi.org/10.15121/2205632).
- License: **CC BY 4.0**. The submission page JSON-LD declares
  `"license": "https://creativecommons.org/licenses/by/4.0/"`, and
  `download.sh` re-checks that line on every run.
- Attribution: Sanvean Technologies (bit sensors, GameChanger merge), National
  Oilwell Varco (BlackBox HF tool), Utah FORGE / U.S. DOE Geothermal Data
  Repository. The CSVs carry a Sanvean disclaimer of warranties: there is no
  accuracy guarantee, but no use restriction.
- Only `Sanvean Data with Black Box OUTPUT DATA.zip` (179,545,537 bytes) is
  fetched. The password-protected sibling `... added - GC Filesets.zip`
  (proprietary GameChanger filesets) is never fetched. Preflight also rejects
  any encrypted member.

## Natural record and scope

One bit run CSV member is one natural record: BHA 11 to 17, depth in/out
4,980 to 8,085 ft, tools SN5105 (BHA 11), SN5104 (BHA 12, 13, 15, 16) and
SN2232 (BHA 14, 17). BHA 16 is published as "PART2" only. Its part 1 is not
in the archive.

The scope is intrinsically limited to **7 records per series**, the complete
published population for this well and tool chain. The 7 members hold 805,007
data rows (40,245 in BHA 14 to 170,056 in BHA 17), of which 530,349 are
native-phase rows. Each channel keeps **526,374 native values**: 26,105 /
120,471 / 91,150 / 30,815 / 107,826 / 65,320 / 84,687 for BHA 11 to 17. All
70 (run, channel) pairs pass the exclusion policy, giving **70 samples,
5,263,740 values and 42,109,920 bytes** (4,210,992 bytes per series). Every
channel has the same dropped rows, because the BBHF block is missing or
interpolated as a whole:

| BHA | data rows | native-phase rows | kept values | native missing | interpolated dropped | off-phase empty |
|---|---|---|---|---|---|---|
| 11 | 75,092 | 26,105 | 26,105 | 0 | 48,955 | 32 |
| 12 | 132,474 | 120,471 | 120,471 | 0 | 12,003 | 0 |
| 13 | 104,893 | 91,289 | 91,150 | 139 | 13,604 | 0 |
| 14 | 40,245 | 30,861 | 30,815 | 46 | 9,384 | 0 |
| 15 | 163,145 | 107,826 | 107,826 | 0 | 55,319 | 0 |
| 16 | 119,102 | 65,538 | 65,320 | 218 | 53,564 | 0 |
| 17 | 170,056 | 88,259 | 84,687 | 3,572 | 78,235 | 3,562 |

Per-sample counts (`missing_rows_dropped`, `interpolated_rows_dropped`,
`off_phase_missing_rows`) are in the index and in
`filtered/<id>/ingest_stats.json`; build and verify write them identically.

## Native 1 Hz lattice

In every member, the rows whose `DateTime` ends with one fixed millisecond
suffix form a strict 1.000 s lattice: `.320` in BHA 11 and `.000` in BHA
12 to 17. These are the BlackBox HF native records. All other rows come from
the Sanvean/EDR merge clock (for example `.000` rows in BHA 11, `.933` in BHA
14, `.164` in BHA 15, and drifting suffixes in BHA 11 to 13). In those rows
each BBHF cell equals the linear time interpolation of the two bracketing
native records, to print rounding. Keeping them would mix two generation
processes, in proportions from 9% (BHA 12) to 65% (BHA 11) of the rows, so
they are dropped: 271,064 rows per channel, 34% of the previously kept values.

`verify.sh` proves that the filter is right and loses nothing:

- `DateTime` is strictly increasing in every member.
- Native-phase rows step by exactly 1.000 s, except two pinned gaps (BHA 14:
  585 s after `2023/05/17 08:22:50.000`; BHA 15: 35 s after
  `2023/05/18 02:53:19.000`). Any other step, or a missing pinned gap, is
  fatal.
- Every dropped off-phase cell that is not missing equals the linear
  interpolation of the bracketing native records within 1e-4 absolute, for
  all 10 channels. A cell without both brackets, or with a missing bracket,
  is fatal. The realized maximum error is 9.9e-6.

## Conversion

1. Stream each deflate member and skip the `#` disclaimer lines. Locate the
   header row starting with `DateTime,` by name, because the header column
   count differs between members (94 to 108 columns).
2. Keep only rows whose `DateTime` ends with the run's pinned native phase
   (`.320` for BHA 11, `.000` for BHA 12 to 17). Every row is still checked
   for its field count and for parseable cells.
3. Select each channel by the column name before the unit in parentheses.
   Units are labelled inconsistently between members (for example
   `BBHF_TOB_mean(kft-lbs)` in BHA 11 and 12, `(au)` later), but the numbers
   are the same raw channel. Exactly one match is required.
4. On native rows, empty cells and `-999.25` are missing, and the row is dropped from that
   channel only. Any other unparseable or non-finite value is fatal.
5. Parse with `float(text)`, the nearest IEEE-754 double of the published
   decimal (trailing zeros stripped). No rescaling or
   rounding is applied. Values are written in file (time) order as raw
   little-endian float64.
6. A (run, channel) sample is kept only if it has at least 1,000 values, at
   least 200 distinct values, a distinct ratio of at least 0.01 and a top-value
   share of at most 50%. Excluded pairs are reported in
   `filtered/<id>/ingest_stats.json`.

Not emitted: surface EDR channels (hookload, WOB, flow, SPP, ...), which sit on
coarse lattices; Sanvean bit-sensor shock/gyro columns; BBHF min/max
statistics; offset-corrected `*_corr` columns, which are empty in several
runs; battery voltage; timestamps; depths.

## Caveats

- The values are decimal CSV text, not binary-native doubles. Print
  precision of the native records: about 90% of cells have 4 decimals in BHA
  11, 12, 13, 15, 16 and 17 (SN5105, SN5104, and SN2232 in BHA 17). In BHA 14
  (SN2232), about 90% have 5 decimals.
- Distinct ratio per sample, from the rebuilt index: DWOB 0.75 to 0.92, TOB
  0.43 to 0.88, gyro 0.33 to 0.90, IP 0.49 to 0.82, AP 0.30 to 0.66,
  temperature 0.23 to 0.72, lateral mean 0.25 to 0.70, lateral sdev 0.21 to
  0.65, axial sdev 0.15 to 0.57, and axial mean 0.04 to 0.29 (the weakest).
  The largest top-value share is 0.14 (lateral sdev).
- The tool repeats whole records (sample-and-hold): a native record whose 10
  channels are all identical to the previous one. There are 1,930 such
  records in BHA 12, 2,899 in BHA 17 (including one 42-row block), 135 in
  BHA 13 (including three 42-row blocks), 97 in BHA 15 (including one 83-row
  block), and 16 or fewer in BHA 11, 14 and 16. They are kept as published.
- Weight on bit and torque on bit are uncorrected bridge outputs. DWOB spans
  -132,210.6 to +63,935.4 across runs (BHA 17 reaches the minimum, BHA 12 the
  maximum). TOB spans -1,772 to 19,712.
- Off-bottom and zeroed stretches are kept as published, for example AP/IP
  near 0 in BHA 13 and 17, and temperature down to 23 C in BHA 17.
- The 10 series are parallel channels of the same native records, so they
  share time structure.

## Scripts

- `download.sh`: runs the self-test, fetches and checks the submission page
  (license line) and the ReadMe (sha256), then fetches the zip with resumable
  curl. It checks the pinned whole-file sha256 (also written to `zip.sha256`) and runs `preflight`: size,
  central-directory SHA-256, per-member name/CRC32/sizes, full CRC check, no
  encryption, and required columns present.
- `build.sh`: runs the self-test and preflight, then builds with
  `zipfile` + `csv`.
- `verify.sh`: rebuilds with an independent parser (own central-directory
  walk, raw inflate with CRC check, plain line splitting, own `DateTime`
  parser). It proves the native lattice and the interpolation of every
  dropped row, byte-compares every sample, every index row and the
  per-sample counts in `ingest_stats.json`, applies the same missing-value and
  exclusion policy, rejects constant or duplicate samples and stray files, and
  checks the manifest per-series `sample_count` and `total_size_bytes`.
