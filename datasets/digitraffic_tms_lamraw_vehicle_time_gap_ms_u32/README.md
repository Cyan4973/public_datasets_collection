# digitraffic_tms_lamraw_vehicle_time_gap_ms_u32

Per-vehicle same-lane time gaps, in integer milliseconds, recorded by
Fintraffic's road traffic measurement stations (TMS, Finnish "LAM"). Each
sample holds every valid vehicle's gap from one station-day raw result file,
in passing order, as uint32 little-endian.

Source: Fintraffic / digitraffic.fi, license CC 4.0 BY
(<https://www.digitraffic.fi/en/terms-of-service/>: "Fintraffic's open data is
licensed under the Creative Commons 4.0 By license."). Modification: only the
time-interval field of valid rows is kept; sentinels and faulty rows dropped.

## Source

- Documentation: <https://www.digitraffic.fi/en/road-traffic/lam/> (raw-data
  URL pattern, 16-field order, faulty rule; "The data is converted to a CSV
  format but not altered in any way.").
- Files: `https://tie.digitraffic.fi/api/tms/v1/history/raw/lamraw_<tmsNumber>_<yy>_<ordinal day>.csv`.
  No listing; unknown names return 403.
- Row: `146;24;100;0;0;1;730;3.800;1;1;1;88;0;173;855;0` = station, yy, doy,
  hour, minute, second, ms, length (m), lane, direction, class, speed (km/h),
  faulty, total time (1/100 s since midnight), **time interval (ms)**,
  technical.

## What field 15 is

The provider labels it only "time interval (technical)". Checked on full
probe files (lamraw_146_24_164, lamraw_203_24_346, lamraw_726_24_73 and a
3 MB prefix of lamraw_146_24_100):

    field15 == (t_this - t_prev_same_lane) - length_this / speed_this

within 15 ms for 99.92-99.93% (busy) and 99.5-99.6% (quiet stations) of
valid rows, where t is the row timestamp (fields 4-7). The alternatives
"raw headway" (0%) and "headway minus the previous vehicle's occupancy"
(29-39%) do not fit. So the timestamp marks the vehicle's rear passing and
field 15 is the empty time from the rear of the previous vehicle to the front
of this one (the classic traffic-engineering "gap"). Remaining mismatches
follow faulty rows. `verify.sh` re-checks this relation (>= 97% per sample).

The first valid vehicle of each lane (and after a logger restart) carries a
Unix epoch in ms (e.g. 1718150403281) instead of a gap. Such values are
>= 2^32, are checked to lie within one day of the file day, and are dropped.

Field 15 = 99999 is an undefined-gap code. Found in the build phase (it made
two station-days fall below the 97% relation share): across all 240 files,
44,241 of the 44,255 valid rows with 99999 have a same-lane headway shorter
than the vehicle's own occupancy, so the gap would be negative (overlapping detections; 83% class 1 cars,
9% class 5). None equals a real
99999 ms gap, and neighbouring values (99990..100010) occur only 1-4 times
each. These rows are dropped. With them dropped, the relation holds for
99.999% of the remaining checkable rows. `verify.sh` requires at least 95% of
the 99999 rows to have a negative computed gap (realized 99.968%).

## Selection (deterministic: `discover.sh`, `scripts/select_sources.py`, `sources.tsv`)

1. Stations API snapshot (dataUpdatedTime 2026-12-18T05:09:57Z, 520 stations).
2. HEAD on four fixed 2024 Wednesdays: 2024-03-13 (doy 73), 2024-06-12 (164),
   2024-09-11 (255), 2024-12-11 (346). 1,905 of 2,080 answered 200; 463
   stations have all four.
3. Drop stations with any file modified > 30 days after measurement (10 such
   files exist; the earlier LAM speed recipe found foreign shifted-layout rows
   in republished files), stations whose smallest file is < 600,000 bytes
   (~7,000 vehicles), and stations within 250 m of a better-ranked one.
   201 stations remain.
4. Take 60 stations evenly spaced over the summed-size ranking, from
   st101 Länsi-Pakila (Helsinki Ring I, ~125k vehicles/day) to regional roads
   such as vt9 Liperi or vt3 Hämeenkyrö (~11k vehicles/day).
   240 files, 463,923,565 bytes, sizes and S3 ETags pinned.

One year, one logger process, one field, one unit. Traffic density shifts the
scale of the gap distribution between stations (busy roads: median ~1.8 s;
quiet roads: median ~5-6.5 s, longer night gaps), which is the natural range of
the quantity rather than a different regime.

## Conversion

- Every row: 16 fields; fields 1-3 equal the filename's station, 24, doy;
  valid, never-decreasing time of day; lane 1..20; direction 1|2; class 1..9;
  faulty flag 0|1; decimal field 15. Otherwise the build fails.
- Faulty rows dropped; epoch sentinels and the 99999 code dropped (see above).
- Every other valid row: 0 <= v < 2^32, written as uint32 LE in file order
  (lanes and both directions interleaved as recorded; not sorted).
- Station-days with < 5,000 kept values would be excluded whole (none
  expected; listed in `filtered/<id>/build_stats.json`).
- Output: `samples/<id>/tms_vehicle_time_gap_ms_u32/lamraw_<tms>_24_<doy>.u32`
  and `index/<id>/samples.jsonl` (with share of values > 65535 and max).

## Realized content

240 samples (60 stations x 4 days), 8,202,200 values, 32,808,800 bytes
(9,932..126,219 values per sample, median 27,534) from 463.9 MB of CSV
(about 57 CSV bytes per kept value). Rows: 8,304,225; faulty 56,709;
epoch sentinels 1,061; 99999 codes 44,255.

Share of values > 65,535: 1.99% overall; per sample 0.36%..9.6% (median
2.19%); every sample has some. Bit lengths: 10-14 bits hold 86%; 208 values
need 24-26 bits. Max 66,071,852 ms (lamraw_165_24_164, vt3 Hakuninmaa): that
station-day has a logger outage from about 00:00 to 18:20, so it has only
9,932 values (about 60k on its other days), and the first vehicles after the
outage carry about 18 h gaps. It is kept as recorded. Station 1239 (st815
Lentokentäntie) has 30-42 M ms gaps every day because one lane is nearly unused.
200 of the 240 samples have at least one gap over 1 h (night-time lanes).

Probe-time expectations, for reference: values are heavy-tailed; on probes p10 ~0.8-1.4 s,
p50 1.8-6.5 s, p99 34-180 s, max 1.4 M-24 M ms (up to 25 bits). The share
above 65,535 ms ranges from 0.4% (busiest) to 3.8% (quiet stations).

## Relation to other families

The rejected `digitraffic_tms_lamraw_vehicle_speed_u8` took field 12 (speed,
7 bits, bell-shaped) of the same file type; it is not in the corpus. This
recipe takes a different physical quantity (an interarrival-type gap process
spanning 0..2^25 ms) at a different width. No accepted recipe uses
tie.digitraffic.fi.

## Scripts

- `discover.sh <out_dir>`: metadata-only resolution (stations GET + HEADs) and
  selection; reproduces `sources.tsv` while files stay unchanged.
- `download.sh`: resumable curl (`-C -`, stall-based speed limit), with a
  `Digitraffic-User` header; checks size, MD5 against the pinned ETag and the
  first-row schema. A size change (upstream regeneration) is a hard failure.
- `build.sh` / `verify.sh`: `scripts/lamraw_gap.py selftest|build|verify`.
