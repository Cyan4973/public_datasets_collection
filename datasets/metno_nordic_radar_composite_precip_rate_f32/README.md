# metno_nordic_radar_composite_precip_rate_f32

MET Norway's Nordic weather-radar composite (thredds.met.no
`remotesensing/reflectivity-nordic`), variable `lwe_precipitation_rate`
(mm/h). It is a 5-minute PCAPPI mosaic of up to 35 Norwegian, Swedish and
Finnish C-band radars on the 1 km Lambert `nordiclcc-1000` grid
(2134 x 1694). The recipe keeps one complete frame per month: the 15th at
12:00 UTC, 2021-01 to 2025-12, 60 frames. Each frame is stored as raw
little-endian float32, with the publisher's bit patterns unchanged.

## Source and selection

- Daily NetCDF files hold 288 frames each and weigh 0.6-1.3 GB. The recipe
  does not download them. It asks OPeNDAP (`dodsC`) for a single-frame
  binary subset of 14,475,715 bytes:
  `<file>.nc.dods?lwe_precipitation_rate%5Bt:1:t%5D%5B0:1:2133%5D%5B0:1:1693%5D`.
  Tomcat rejects raw brackets, so they are percent-encoded.
- `discover.sh` (metadata only) read the 60 monthly catalogs. For each of the
  60 files it also read the time axis and the DAS. It then wrote
  `file_list.tsv`, pinned by sha256 in `download.sh`.
- `t` is the index whose epoch is exactly 12:00:00 UTC. That is 144 on
  complete days. Three days have gaps in their time axis: 2021-06-15 uses 131,
  2023-02-15 uses 22 and 2023-07-15 uses 143.
- Only the `nordiclcc-1000` era is used (2021-01 onward). The 2018-2020 files
  use the `laea-yrwms-1000` grid and are excluded.
- The number of mosaic nodes changes per file (28-35, see the `missing_nodes`
  column in `file_list.tsv`). So the fill share, meaning cells outside
  coverage, changes too.

## Pipeline

- `download.sh` runs one request at a time, because the server asks for no
  parallel sessions. It uses curl retries and stall detection. There is no
  resume, because the server ignores Range on `.dods`. Liveness is checked
  with a tiny strided subset. Each frame is rejected unless all of these hold:
  - exact size 14,475,715 bytes;
  - exact DDS text;
  - XDR length words equal to 3,614,996;
  - time map equal to the pinned epoch;
  - Yc/Xc maps whose sha256 matches the 1 km nordiclcc grid;
  - DAS `mosaic_info` equal to the pin;
  - no NaN or negative values;
  - the frame passes the degeneracy rules below.

  Each frame's sha256 is recorded in `sha256.tsv`.
- `build.sh` runs `scripts/selftest.py`, then `scripts/metno_radar.py build`.
  The build byte-swaps the f32 words with `array('I')`, with no float
  conversion. It writes `samples/<id>/lwe_precipitation_rate_f32/*.bin` and
  `index/<id>/samples.jsonl`. Index rows also carry the time, the source URL,
  the missing nodes, fill/zero/positive counts and min/max over valid cells.
- `verify.sh` runs `scripts/verify_radar.py`, which is a separate parser:
  - it parses the DDS with a regex;
  - it checks Yc/Xc arithmetically;
  - it compares bytes by lane slicing, which proves bit identity with the
    source;
  - it recomputes statistics from float32 values and compares them with the
    index;
  - it checks for duplicates and checks the manifest totals.

## Missing values and degeneracy

- Fill `9.96921e36` (word `0x7cf00000`) and exact `0.0` are kept in place.
- Any of the following is fatal:
  - NaN, Inf, a negative value or -0.0;
  - fill fraction outside [0.20, 0.79];
  - any single value covering at least 80 % of a frame;
  - fewer than 1000 positive cells, or fewer than 20 distinct positive rates;
  - a maximum above 100000 mm/h (a garbage-word sanity bound only: the
    publisher keeps radar clutter/hail artefacts, e.g. 1503 mm/h on 2023-04-15
    and 2544.5 mm/h on 2024-06-15, and these are collected as published).
- Dry frames are sparse. A probe of 2022-03-15 12:00 found 33.6 % fill,
  64.5 % zero, 72k positive cells and 163 distinct values. The schedule is
  fixed and was not cherry-picked.

## Caveats

- **The values form a lattice.** Rates are a Z-R image of quantized
  reflectivity: about 150-220 distinct positive values per frame, and the
  lattice differs between files. The publisher's native dtype is Float32.
- **Licence.** The licence rests on two server-wide statements, because the
  files carry no licence attributes:
  - the thredds.met.no footer: "All data is freely available under NLOD and
    CC BY 4.0 unless other licenses are explicitly referred in the data
    files";
  - MET Norway's licensing page.

  The licensing page excepts data produced by partners. The composite
  includes SMHI and FMI radars, which publish their own data under CC BY 4.0.
- **Credit:** "Data from The Norwegian Meteorological Institute (MET Norway)".
