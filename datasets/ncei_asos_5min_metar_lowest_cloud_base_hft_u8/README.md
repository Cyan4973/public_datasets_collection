# NOAA NCEI ASOS 5-Minute (DSI 6401) Lowest Cloud-Layer Base Height, UInt8

One primary uint8 series: the base height of the lowest reported sky-condition
layer in every ASOS 5-minute METAR-format report, as the native 3-digit
hundreds-of-feet code, one sample per station-month.

- Source: NOAA NCEI "5-Minute Surface Weather Observations from the Automated
  Surface Observing Systems (ASOS) Network", DSI 6401
  (`https://www.ncei.noaa.gov/data/automated-surface-observing-system-five-minute/access/`).
- License: U.S. Government work, public domain (17 U.S.C. 105). The NCEI ISO
  record `gov.noaa.ncdc:C00418` carries only a "Cite as" request
  (`... NCEI DSI 6401_02`) and distribution/use-liability disclaimers. That is the
  same basis as the accepted `noaa_asos_1min_pg1_wind_speed_u8` and
  `noaa_asos_1min_pg2_temperature_dewpoint_i8` recipes. `download.sh` fetches the
  record and checks its content.
- Scope: 250 stations x 4 months of 2024 (January, April, July, October), giving
  1,000 pinned station-month files (1,168,600,150 bytes). Station-months that
  fail the degeneracy rule below are excluded. The realized count is recorded
  in the manifest and in `filtered/<id>/ingest_stats.json`.

## Realized output (build of 2026-12-20)

- 849 samples from 248 stations, 6,893,973 values = 6,893,973 bytes; median
  8,432 values per sample, minimum 4,986. Per month: Jan 247, Apr 241, Jul 207,
  Oct 154.
- 151 station-months excluded: 143 because 255 (CLR) covers at least 80%
  (mostly dry July/October months in the West and Plains), and 8 because K2WX
  and KMTP report no sky groups at all (no ceilometer), so they yield 0 values.
- 86 distinct values. 255 makes up 50.2% of all values (the probe files
  suggested about 34%). 0.81% of values are layers above 12,000 ft (values
  121..254), from 43 augmented stations. 2,584 lowest layers above 25,400 ft
  were capped to 255.
- Dropped reports: 108,415 with no sky group, 890 duplicate timestamps, and 44
  non-structural lines, out of 8,101,039 lines.
- The "first group is the lowest" rule was checked across all 1.36 M
  multi-layer reports in the download. Only 11 have a later group lower than
  the first, and all 11 are garbled or concatenated transmissions.

## Record format

Each `.dat` line is one 5-minute report:

```
03017KDEN DEN20240301000010503/01/24 00:00:31  5-MIN KDEN 010700Z 19012KT 10SM CLR 02/M11 A2983 ... RMK AO2 T00221106
24233KSEA SEA20240304213013503/04/24 21:30:31  5-MIN KSEA 050530Z 06006KT 8SM SCT003 BKN027 OVC065 01/M01 A2994 ... RMK AO2 ...
```

The identification portion (WBAN, ICAO, call sign, LST `YYYYMMDDHHMM`) is
followed by ` 5-MIN `, the ICAO, the UTC `ddhhmmZ` and the unedited METAR body.
Per the DSI 6401 documentation, cloud height is computed over a 30-minute
accumulation, so the series is piecewise constant with bursts.

## Value convention

| value | meaning |
|-------|---------|
| 0..254 | `hhh` of the first (lowest) `FEW/SCT/BKN/OVC/VVhhh` group: hundreds of feet AGL, stored unchanged (`BKN019` gives 19, `OVC000` gives 0) |
| 255 | derived sentinel for "no layer reported": `CLR`/`SKC`, or a lowest layer coded above 254 (above 25,400 ft, observer augmentation only; counted as `layer_above_254_capped`) |

The values sit on the ASOS/METAR reporting lattice: 100 ft steps up to
5,000 ft, 500 ft steps up to 10,000 ft, and 1,000 ft steps above. Unaugmented
sites stop at the 12,000 ft ceilometer limit (120). Towered sites with observer
augmentation report higher layers, for example BKN220 at KDEN and FEW250 at
KPHX. That uses the same lattice and unit, and the index records
`layer_above_12kft` per sample so the augmented share can be read off.

## Parsing rules (`scripts/asos5.py`)

1. A line is structural when it is printable ASCII, has 5 WBAN digits, the
   expected ICAO, a 12-digit LST timestamp in the file's year-month, and
   `5-MIN <ICAO> ddhhmmZ`. Other lines are dropped and counted, and the build
   fails if they exceed 5% of a file.
2. The body is cut at the first ` RMK`, so remark ceilings such as `CIG 010 RY11`
   are ignored.
3. The first whitespace token that matches
   `^(FEW|SCT|BKN|OVC|VV)(\d{3}|///)(CB|TCU|///)?$` is the lowest layer. METAR lists
   layers in ascending order, and the probe files never had a later group lower
   than the first. If that token has height `///` (unknown), the report is
   dropped (`unknown_height_dropped`).
4. If there is no sky group, `CLR` or `SKC` gives 255.
5. If there is no sky group and no `CLR`/`SKC` (sensor missing `M M M M /M`,
   `CHINO`, or truncated or garbled bodies), the report is dropped and counted
   (`no_sky_dropped`). It is never merged with CLR.
6. For each LST timestamp, only the first report that yields a value is kept.
   Retransmitted duplicates are dropped (`duplicate_time_dropped`).
7. A station-month is excluded, and listed with its reason, when it yields
   fewer than 1,000 values, fewer than 3 distinct values, or one value covering
   at least 80% of the sample. Clear-sky-dominated arid station-months are the
   expected case.

`verify.sh` re-derives every sample with a separate whole-line regex parser.
It checks bytes, sha256, every per-sample counter, the exclusion set, the
floors and the manifest totals. `build.sh` first runs a synthetic self-test
covering CLR, VV, OVC000, CB/TCU suffixes, `FEW///`, missing bodies, capped
layers, duplicates, RMK content, other-month lines and malformed groups.

## Station selection (`discover.sh`)

The rule is content-blind. A station qualifies when its id is a 4-character
ICAO id and all four 2024 month files are listed at 900,000 bytes or more
(about 6,400 reports, a mostly complete month). That gives 533 stations. The
sorted list is sampled at the evenly spaced positions
`floor(i * 533 / 250)`, which yields 247 CONUS `K` stations and 3 Alaska `PA`
stations from every region. `sources.tsv` pins each file's size and listing
timestamp.

## Download

The download is about 1.17 GB for 6.9 MB of kept output (one byte per
report). The extraction ratio is poor, but NCEI offers no leaner source of the
5-minute sky groups, and the absolute kept signal is 6.9 M values.
`download.sh` uses resumable curl (`-C -`, `--speed-limit/--speed-time`) with
exact per-file sizes, then runs `asos5.py validate`. That check needs a
trailing LF, at least 1,000 lines, and at least 95% of lines carrying the
station, month and ` 5-MIN <ICAO> ` tag.

## Files

- `discover.sh`: regenerates `sources.tsv` from the NCEI directory listings
  (metadata only).
- `sources.tsv`: the 1,000 pinned station-month files.
- `download.sh`, `build.sh`, `verify.sh`, `scripts/asos5.py`.
