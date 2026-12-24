# gridMET daily mean 10 m wind-from direction, CONUS 1/24 degree, UInt16

One primary series: the gridMET (METDATA, Abatzoglou 2013) daily mean 10 m
wind direction, the `wind_from_direction` variable of the annual `th_YYYY.nc`
files on the Northwest Knowledge Network. Each sample is one complete daily
CONUS field of 585 x 1386 native UInt16 integer degrees clockwise from north
(0..360), with fill 32767 outside CONUS. The stored values are unchanged.

## Scope

- Years: 1980, 1990, 2000, 2010, 2021, 2024. These are closed, permanent
  years (no `last_permanent_slice` / `last_provisional_slice` /
  `last_early_slice` root attributes). 2020 was dropped: `th_2020.nc`
  (written 2021-05-11, never reprocessed) still has
  `last_permanent_slice=306`, so Nov-Dec 2020 remain provisional; 2021
  (written 2022-03-03) replaces it. The 2021 file (rewritten 2022-03-03) and the 2024 file
  (rewritten 2025-03-03) carry the description "Daily mean wind direction
  (10m)"; the 2019-written files say "Daily mean wind
  direction". Same variable, unit, grid and fill.
- Days: the 1st and the 15th of every month, so 24 per year and 144 samples.
  The slice index is `(date - Jan 1).days`, which handles the leap years
  1980, 2000 and 2024.
- Size: 144 x 810,810 values = 116,756,640 UInt16 = 233,513,280 bytes. The
  six downloads total 168,176,625 bytes.
- Excluded: the other gridMET variables (wind speed `vs` is a different
  regime and is deliberately left out), the other th years, and the
  provisional current-year file.

## Licence

The CC0 1.0 dedication is on https://www.climatologylab.org/gridmet.html:
"This work ( METDATA , by John Abatzoglou ) is free of known copyright
restrictions." The badge links to creativecommons.org/publicdomain/zero/1.0.
`download.sh` fetches the page on every run and checks both strings. The
page also links the NKN directory as the direct NetCDF download.

## Decode

- `scripts/h5lite.py` is a byte-identical copy of
  `datasets/noaa_goes16_glm_lcfa_event_energy_u16/scripts/h5lite.py`
  (sha256 `9edb9719...eacc`). It handles a pure-stdlib HDF5 subset: superblock
  v0, v2 object headers, dense links and attributes, and v1 chunk B-trees.
- `wind_from_direction` has dataspace (day, lat, lon) = (365|366, 585, 1386).
  Ignore the netCDF `dimensions` attribute ("lon lat time"): the HDF5
  dataspace is authoritative, and the coordinate arrays confirm lat descends
  from 49.4 and lon ascends from -124.7667.
- The variable is chunked (61, 98, 231) with deflate level 9, giving 216
  chunks. Edge chunks (days 305.., lat rows 490..584) are stored padded to the
  full chunk shape and are cropped. Lon divides exactly (6 x 231).
- The chunk B-tree has nodes in mid-file, so the whole file is read into
  memory (about 28 MB).
- Build resolves the name-index links and copies cropped rows chunk by chunk.
  Verify resolves the creation-order links and gathers each output row from
  typed chunk arrays. Every sample is byte-compared, and every index row is
  recomputed with a separate histogram route.
- `scripts/selftest_gridmet.py` runs before download checks, build and
  verify. It covers a synthetic cube with partial edge chunks on every axis
  and poisoned padding, the leap-year calendar, agreement between both
  statistics routes, and the HEAD parser.

## Missing values

The fill 32767 is kept as stored. About 40% of the grid is fill (the static
non-CONUS mask). Index `nonfill_min`/`nonfill_max` exclude the fill, and
`stored_min`/`stored_max` include it. All four come from the stored UInt16
values. Both 0 and 360 are kept (360 means north, a source quirk). These are
fatal: any value in 361..32766, a fill share outside [0.30, 0.50], fewer than
100,000 non-fill cells or 90 distinct values, one value holding at least 80%
of the grid, a missing chunk, or duplicate samples.

## Pins

`scripts/gridmet_th.py` `PINS` pins Content-Length, ETag and Last-Modified
for each file. A HEAD check runs before every transfer, and any drift is
fatal. NKN publishes no checksums. The first complete download writes
`downloads/<id>/sha256.observed.tsv`, and those digests are then pinned in
`PINS`. All six digests are now pinned (2021 was added on 2026-12-23).

## Realized output (build 2026-12-23)

144 samples, 233,513,280 bytes. A single static fill mask covers 40.32% of
every field. The non-fill range is 0..360: 360 occurs in 47 of the 144
samples. 30.5% of the non-fill values are above 255. Strict v2 / zlsim gives
STRONG, with no clone. The nearest family is umich_nclt_hokuyo range codes
(fdist 0.50, d_bf 1.75). The nearest direction-like family is
mpc_hls2 view azimuth (fdist 0.71). The ecmwf vo500, dwd_icon u16 and
nrel_wtk u16 families are not among the ten nearest.

## Probe evidence (2026-12-23, range requests only)

- Metadata from th_1980, th_2010 and th_2024 matches the checks above.
- Two 61-day chunk blocks of th_2010 decoded to 9 day fields. Fill share was
  0.4032, with 360 distinct non-fill values 0..359. Between 20% and 57% of
  non-fill values were above 255, and zlib-9 compressed each field about 20x.
- An early Strict v2 run on those 9 fields gave STRONG. The nearest family
  was umich_nclt_hokuyo range codes (fdist 0.50), and no family was a clone.

## Run

```
bash staging/gridmet_daily_wind_from_direction_deg_u16/download.sh
bash staging/gridmet_daily_wind_from_direction_deg_u16/build.sh
bash staging/gridmet_daily_wind_from_direction_deg_u16/verify.sh
```
