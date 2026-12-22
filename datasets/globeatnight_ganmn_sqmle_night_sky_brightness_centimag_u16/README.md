# Globe at Night GaN-MN SQM-LE night-sky brightness (uint16 centi-mag/arcsec^2)

Zenith night-sky brightness from the networked Unihedron SQM-LE photometers of
the Globe at Night Sky Brightness Monitoring Network (GaN-MN, NSF NOIRLab).
Each station reports `nsb` (mag/arcsec^2, at most 2 decimals) about every 30 s.
The recipe keeps one sample per station per monthly release, stored exactly as
integer centi-mag/arcsec^2 in little-endian uint16.

## Source

- Page: https://globeatnight.org/gan-mn/ lists monthly CSV releases
  `GaN-MN_<Month>_<Year>.csv` for 2022-2026 as bit.ly links to Google Drive
  files (165-267 MB each). Files cover 00:00:00 on the 1st to 23:59:59 on the
  last day UTC, sorted by `received_utc`, and are posted about six months
  later. The 2014-2021 releases are Drive folders and are not used.
- Header (UTF-8 BOM, CRLF):
  `id,created,received_utc,received_adjusted,sqmle_serial_number,nsb,sensor_frequency,sensor_period_count,sensor_period_second,temperature,device_code`
- Selection (`months.tsv`): 10 months spread over years and seasons:
  2022-07, 2023-01, 2023-04, 2023-10, 2024-01, 2024-07, 2024-10, 2025-04,
  2025-07, 2026-01. That is 2,120,765,074 bytes in total. The bit.ly links were
  resolved to Drive file ids on 2026-12-21. Each file's size, Content-Disposition
  name and Last-Modified were read with 300-byte range GETs (HTTP 206).

## License

- https://globeatnight.org/maps-data/ says: "Globe at Night data is made
  available under a Creative Commons Attribution 4.0 International License."
- The GaN-MN page appears under the same "Maps & Data" menu and says: "About
  the GaN-MN Data: Globe at Night is hosting data taken by this network. It
  can be downloaded as a CSV file ...".
- Coverage argument: the network files are published and distributed by Globe
  at Night (NOIRLab) as Globe at Night data. The CC BY statement is at
  program/site level, not printed next to the GaN-MN links. The judge should
  weigh this.
- Attribution: Globe at Night - Sky Brightness Monitoring Network, NSF
  NOIRLab.

## Selection and conversion

1. Parse each CSV. `nsb` text `W[.F[F]]` becomes `W*100 + F` with F padded
   to 2 digits. Trailing zeros are stripped upstream: `13.4` = 1340, `0` = 0.
2. Group rows by `device_code`, sort by `(received_utc, id)` and drop repeated
   ids.
3. Keep a station-month only if all of these hold. Otherwise drop it whole;
   nothing is rounded or trimmed.
   - every `nsb` is a non-negative decimal with at most 2 fraction digits.
     PAOF writes 3 decimals, e.g. `18.396`, and is excluded.
   - it has at least 20,000 rows.
   - the median timestamp step is 25-35 s. This drops stations reporting
     every 60 s (Tura, BO, BMCO, TSO), ~49 s (PAOF) and 300-900 s (Dal, UO,
     Nrnr, LASO, SkO, GMARS, Jub, OCO, SR).
   - the zero fraction is below 0.80. Daylight zeros are typically 20-65%;
     the authoring probe saw DAO and GUT windows at 90-100%.
   - the maximum is at most 30.00 mag and there are at least 50 distinct
     values.
4. Write `<tag>_<station>.u16` under
   `samples/<id>/ganmn_sqmle_nsb_centimag_u16/`. `samples.jsonl` holds per
   sample: month, station, SQM-LE serials, start/end UTC, min/max, zero count,
   distinct count, gap count (steps > 45 s), max step, duplicate ids dropped,
   out-of-month rows and sha256. Every station-month decision, with its
   reason, goes to `filtered/<id>/station_month_decisions.jsonl`.

Only `nsb` is emitted. `sensor_frequency`, `sensor_period_*` and
`temperature` are other quantities. `0` is the meter's own daylight or
saturation reading. It is kept as a native value, so a sample shows nightly
blocks of 1000-2200 values with twilight ramps between zero runs.

## Homogeneity

The material is one instrument model (Unihedron SQM-LE), one unit, one 0.01
lattice and one ~30 s cadence. Stations with other cadences or 3-decimal
firmware are excluded rather than mixed in. Urban and dark sites differ in
level, but they share the unit, lattice and generation process.

## Scripts

- `download.sh`: curl `-C -` resume into `.part` with stall detection. It
  checks the pinned size (Content-Range or Content-Length, then on-disk size)
  and the file name, rejects HTML (Drive quota) pages, and runs
  `ganmn.py check-csv`: BOM header, CRLF tail, first/last row inside the
  month. It records SHA-256 values in `downloads/<id>/download_manifest.tsv`.
- `build.sh`: self-test, then the byte-split parser with integer digit
  arithmetic. It processes the months in parallel.
- `verify.sh`: an independent `csv.reader` + `Decimal` + `strptime` parser.
  It re-applies the same selection, compares bytes, sha256 and statistics with
  the index, rejects constant, mostly-zero or low-distinct samples, and checks
  manifest totals.

## Probe evidence (authoring)

The authoring probe decoded mid-file chunks: 5 MB of 2026-01, 5 MB of
2022-07, and 30 MB each of 2024-01 and 2024-07.
- Every 30 s station uses at most 2 decimals. PAOF is the only 3-decimal
  station seen.
- 31-36 stations appear per window, and about 20-25 of them qualify.
- A Strict v2 gate run on 43 probe station-chunks (about 5 days each) gave
  `STRONG`. The nearest family was `usdot_amcd_bsm_heading_speed_codes_u16`
  (fdist 0.46). There were no fill warnings.

## Realized build (2026-12-21)

- Download: 10 CSVs, 2,120,765,074 bytes. Every pinned size matched, and the
  SHA-256 values are now pinned in `months.tsv`.
- The files hold 20,881,462 CSV rows and 392 station-months. 257 are kept:
  116 have fewer than 20k rows, 10 do not have a 30 s cadence, and 9 have
  more than 2 decimals. No station-month reached the 80 % zero threshold;
  the maximum is UiTM 2023-10 at 0.72.
- The 257 uint16 samples hold 19,762,617 values (39,525,234 bytes) from 41
  stations. Each sample has 22,405-89,280 values, with a median of 86,393.
  Zeros are 42 % of all values (daylight).
- `verify.sh` matched every sample byte for byte. `gate.py` passed with no
  warnings. Strict v2 gave `OK`: the nearest family is
  `usdot_amcd_bsm_heading_speed_codes_u16` (fdist 0.264, d_bf 0.167, not a
  clone), mode_share is 0.52, and there were no fill or interleave warnings.
