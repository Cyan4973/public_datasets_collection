# GaN-MN SQM-LE night-sky brightness uint16 development

## Outcome

Accepted `globeatnight_ganmn_sqmle_night_sky_brightness_centimag_u16`.

It contains zenith night-sky surface brightness readings from the networked Unihedron SQM-LE photometers of the Globe at Night Sky Brightness Monitoring Network (GaN-MN, NSF NOIRLab). Each sample is one station over one official monthly release, at about 30 s cadence, stored exactly as integer centi-mag/arcsec^2 in little-endian uint16.

No local or downstream family carries sky-quality-meter data. Strict v2 measured the series as `OK`: the nearest family is `usdot_amcd_bsm_heading_speed_codes_u16` (fdist 0.264, d_bf 0.167, c_top3 0.167, gap +1.36%), and it is not a clone.

## Source and rights

- Source: the official GaN-MN monthly CSVs `GaN-MN_<Month>_<Year>.csv`. They are linked from https://globeatnight.org/gan-mn/ and served from Google Drive (`drive.usercontent.google.com`, `confirm=t`).
- Months: 2022-07, 2023-01, 2023-04, 2023-10, 2024-01, 2024-07, 2024-10, 2025-04, 2025-07 and 2026-01.
- Download size: 2,120,765,074 bytes. Every file's size, Drive id, Last-Modified date and SHA-256 are pinned in `months.tsv`.
- License: CC BY 4.0.
  - https://globeatnight.org/maps-data/ contains a "Globe at Night - Sky Brightness Monitoring Network (GaN-MN)" section and ends with "Globe at Night data is made available under a Creative Commons Attribution 4.0 International License."
  - The GaN-MN page calls the network "an extension of the original Globe at Night project" and says "Globe at Night is hosting data taken by this network."
  - The grant is program-level rather than printed next to each CSV link. I accepted the coverage argument.
- Attribution: Globe at Night, Sky Brightness Monitoring Network, NSF NOIRLab.
- The data are marked "provisional" by the publisher.

## Shape and conversion

- Each natural record is one station (`device_code`) over one monthly file. Rows are sorted by `(received_utc, id)`, and repeated ids are dropped; there were none.
- Only the `nsb` column is emitted. The text `W[.F[F]]` becomes `W*100 + F`, with F right-padded to 2 digits, using exact integer arithmetic.
  - This is lossless because the source writes at most 2 decimals and strips trailing zeros.
  - `sensor_frequency`, `sensor_period_*` and `temperature` are excluded.
- `0` is the meter's saturation reading in daylight or bright twilight. The raw rows behind it have sensor_frequency of 0.5-0.6 MHz. It is kept unchanged.
- A station-month is dropped whole, never rounded or trimmed, if any of these hold:
  - any nsb value is empty, negative, malformed or has more than 2 decimals (PAOF firmware);
  - it has fewer than 20,000 rows;
  - its median step is outside 25-35 s;
  - it is at least 80% zeros;
  - its maximum is above 30.00 mag, or it has fewer than 50 distinct values.

## Accepted output

| Quantity | Value |
|---|---|
| CSV rows parsed | 20,881,462 |
| Station-months seen | 392 |
| Kept station-months | 257 |
| Dropped: too few rows | 116 |
| Dropped: not 30 s cadence | 10 |
| Dropped: more than 2 decimals | 9 |
| Stations represented | 41 (22-32 kept per month) |
| Primary values | 19,762,617 |
| Primary bytes | 39,525,234 |
| Sample size (values) | 22,405 min, 86,393 median, 89,280 max |
| Zero share (all values) | 42% (highest sample: UiTM 2023-10 at 0.72; strict_v2 mode_share 0.52) |
| Value range | 0-2563 (night medians 1436-2060) |

## Judge checks

- **Gate:** I ran `gate.py` myself. It passed with no warnings.
- **Verify:** I ran `verify.sh` myself. It exited 0 in 46 s, with errors=0 in all 10 months and a byte-for-byte match through the independent csv.reader + Decimal + strptime path. `build.sh` reads only local pinned files.
- **Bytes:** I decoded samples with `struct '<H'`.
  - The twilight ramps look natural (for example 594, 597, 599 ... rising into night plateaus around 1550).
  - Every sample is on the same 0.01 lattice: 7.9-11.3% of nonzero values are multiples of 10.
  - There are no duplicate sha256 values and no near-duplicate same-month pairs (4-gram Jaccard < 0.3).
  - Serial 978 moves between station codes over time, with no overlap.
  - Five samples come from night-only reporters and contain no zeros.
  - GCH 2026-01 is one anomalous station-month: daytime readings around 10 mag and 421 values above 23 mag. These are genuine published readings and only 1 of 257 samples.
  - GCH's 283 nonpositive steps are distinct late-arriving readings, which I confirmed in the raw CSV rows.
- **Rights:** I fetched both pages and confirmed the CC BY statement and the GaN-MN section on the Maps & Data page. The scripts contain no credentials, and the output contains no personal data.
- **Novelty:**
  - `novelty.py` term and host checks found no match. Full-URL mode crashes on an unrelated manifest URL, so I checked hosts only.
  - The type, instrument and archive checks returned 0/0/0.
  - The vocabulary has no comparable type.
  - Strict v2 gave `OK` with empty redundant-series, sibling-clone, fill and interleave lists.
  - Labeled `new_quantity`: ground irradiance and radiometer time series exist, so this is not a new modality.
- **Volume:** the extraction ratio is 1.9%. That is acceptable because the absolute kept signal is large (39.5 MB, 257 samples of about 86k values), and no projected or per-station source exists.
