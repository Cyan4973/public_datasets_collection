# TII Weigh-in-Motion 2014/2015 heavy-vehicle axle loads and spacings (uint16)

Transport Infrastructure Ireland (TII) published, through data.gov.ie, a one-off
set of per-vehicle weigh-in-motion (WIM) records from a 2014/2015 study at its
national-road WIM stations. This recipe uses the publisher's own
"Gross Vehicle Weight over 3,500 kg" product, which holds the heavy, mostly
commercial vehicles. The second product, all traffic, covers a different
population and is not used.

- Portal: <https://data.gov.ie/dataset/wim-data-2014>
- License: CC BY 4.0 (CKAN `license_id = "CC-BY-4.0"`, organisation
  `transport-infrastructure-ireland`). `download.sh` re-checks this on every run.
- Archive: `https://data.tii.ie/Datasets/WimSensors/wim-2014-gvw-over-3500.zip`,
  89,256,952 bytes, MD5 `b00bd6d7a19beaa6e91b964d497a1680` (the S3 ETag). It holds
  four deflated Redshift UNLOAD slices (`000N_part_00`, ~153 MB of text each)
  with pinned sizes and CRC32 values.
- Site list: `wim-traffic-counters.dat`, 1,248 bytes, six stations (M01 Donabate
  1015, M07 Lewistown 20073, R147 Black Bull 1037, M11 Gorey 20117, N07 Kilteel
  200723, M04 Maynooth 20042).

## Source schema (probed)

Each row is tab-separated, 50 fields:

| field | meaning |
|---|---|
| 1 | MATLAB serial date number, UTC (e.g. `735666.707893518`) |
| 2 | gross vehicle weight, kg |
| 3 | length, mm |
| 4 | number of axles *n* |
| 5 | lane |
| 6 | wheelbase, mm (equals sum of spacings + 1 in probed rows) |
| 7, 8 | headway / gap (always 0 in the probe, not used) |
| 9..48 | 20 pairs (axle load kg, spacing to next axle mm); after *n* axles the spacing and all later pairs are 0 |
| 49 | vehicle class id |
| 50 | site number |

The portal description speaks of "20 fields", but the files hold 20 load/spacing
*pairs*, that is 40 fields. In a 36,224-row probe of the start of member 0,
sum(loads) equalled GVW in every row, *n* ranged from 2 to 9, loads were
80..22,700 kg on a 10 kg grid, and spacings were 500..11,600 mm on a 50 mm grid.
Rows are not in time order inside a member, and every member begins with the
same days, so a station-day spans all four members.

## Output

Two primary series, both little-endian `uint16`, with the values written
unchanged (no scaling):

- `tii_wim_hgv_axle_load_kg_u16`: every axle load of every vehicle.
- `tii_wim_hgv_axle_spacing_mm_u16`: the *n − 1* inter-axle spacings of every
  vehicle.

One sample is one **WIM station-day vehicle log** (`natural_record_kind =
wim_station_utc_day_vehicle_log`): all heavy vehicles weighed by one station
during one UTC calendar day, ordered by timestamp, with axles front to rear.
This is the sensor's continuous event log cut at UTC-day boundaries, as in the
accepted `seismometer_channel_utc_day` and
`azure_functions_region_utc_day_blob_access_log` recipes. A single vehicle has
only 2 to 9 values and is not a sensible compression record. Loads and spacings
are kept as separate homogeneous series, not interleaved. GVW, length, lane,
class, site and timestamp stay out of the primary payload. Site, date and
vehicle count appear in the index rows.

Files: `samples/<id>/<series>/site<site>_<YYYYMMDD>.bin`, indexed in
`index/<id>/samples.jsonl`. Each index row also carries `site_id`, `utc_date`,
`vehicle_count`, `min`, `max`, `distinct_values` and `sha256`.

## Validation and missing-value policy

`build.sh` and `verify.sh` apply the same row rules. `verify.sh` does so with an
independent bytes-level parser.

- exactly 50 fields, numeric syntax, a datenum inside 2014-01-01..2015-12-31
- 2 ≤ *n* ≤ 20; the spacing after the last axle and all unused pairs are 0
- loads and spacings nonzero and ≤ 65535; sum(loads) == GVW

A malformed row is dropped whole and counted. The run fails if more than 1% of
rows are malformed. A station-day is dropped if it has fewer than 1,000
spacings (partial or outage days), if one value exceeds 50% of either series, or
if either series has fewer than 20 distinct values. Both series cover exactly
the same station-days.

Spacing-calibration fault rule. 5-axle articulated trucks have a
steer-to-drive axle spacing of about 3.8 m everywhere, so the median of that
spacing is a fixed-geometry check on the sensor's length scale. For each
(site, lane = field 5, UTC day), build and verify (each with its own code) take
field 10, the first spacing, of every valid 5-axle row. If a lane-day has at
least 20 such vehicles and their median lies outside [3420, 4180] mm
(3800 mm ± 10%), the whole station-day (site, day) is dropped from both series.
For an even count, the median is the mean of the two middle values. Every
flagged (site, lane, date, median, n) is logged, and the drops are counted as
`spacing_calibration_fault` in `ingest_stats.json`.

`verify.sh` re-derives every sample from the archive, applies the same
station-day drops, and compares the bytes. It also checks the index fields, min and max, that no
sample is constant or holds zeros, that no stray files exist, and that the
manifest totals match the output.

## Per-site check

`build.sh` writes per-site quantiles, lattice shares (multiples of 10 and 100 kg
for loads, of 50 mm for spacings) and top values to
`filtered/<id>/ingest_stats.json` and to the build log. A site with grossly
different calibration or lattice can be removed with
`[processing].excluded_sites` in the manifest. Build and verify both honour that
list. The realized per-site results are below.

Site numbering: the N07 Kilteel rows carry site number `20723`, while the site
list spells it `200723` (`NRA_000000200723`). No other site number is unmatched,
so build and verify accept this single alias. Sample files keep the number as
it appears in the rows (`site20723_*.bin`).

| site | location | station-days kept / seen | vehicles kept | load p05/p50/p95 kg | share of loads on 100 kg grid | spacing p05/p50/p95 mm |
|---|---|---|---|---|---|---|
| 1015 | M01 Donabate | 147 / 253 | 498,301 | 1600 / 5300 / 10000 | 97.5% | 1200 / 2700 / 6200 |
| 1037 | R147 Black Bull | 209 / 318 | 174,990 | 1300 / 4700 / 10600 | 86.5% | 1250 / 3400 / 6200 |
| 20042 | M04 Maynooth | 350 / 353 | 958,061 | 1700 / 5200 / 9600 | 96.2% | 1250 / 3050 / 6350 |
| 20073 | M07 Lewistown | 284 / 292 | 754,478 | 1610 / 5000 / 9400 | 94.2% | 1250 / 2850 / 6250 |
| 20117 | M11 Gorey | 88 / 306 | 42,361 | 1240 / 4900 / 9400 | 84.5% | 1250 / 3150 / 6250 |
| 20723 | N07 Kilteel | 346 / 361 | 1,522,410 | 1600 / 5100 / 9900 | 95.2% | 1250 / 2850 / 6300 |

All loads lie on the 10 kg grid and all spacings on the 50 mm grid, at every
site.

Two sensor-fault windows were found and are dropped by the
spacing-calibration fault rule above: site 1015 (M01 Donabate), all lanes,
2014-07-07..07-25, and site 1037 (R147 Black Bull), lane 3, 2014-01-02..07.
In both windows spacings are scaled by about ×0.73–0.75. The tandem peak moves
from 1,300 to about 950 mm, and the 5-axle steer-to-drive median reads
2,700–2,925 mm (about 2,850 mm) instead of about 3,800 mm. Healthy lane-days
lie between 3,650 and 3,950 mm, so the ±10% band leaves a clear margin on both
sides. The rule removes 22 otherwise-kept station-days: 18 at 1015 (07-07..07-10
and 07-12..07-25; 07-11 neither flags nor yields a sample) and 4 at 1037 (01-02, 01-03,
01-06, 01-07). 1037 2014-01-04 also flags, but the 1,000-spacing floor already
drops it. No other lane-day flags.

The monthly steer-axle load medians drift gradually, by ±10–20%, at every site.
This is normal WIM weighing-calibration drift and is kept.

The two
low-volume sites (R147, M11) put fewer loads on the 100 kg grid (85-87% against
94-97%), which is a mild lattice difference. They are kept, and
`excluded_sites` is empty. M11 Gorey loses most of its days to the
1,000-spacing floor because it records few heavy vehicles per day.

## Realized scope

Build of 2026-12-16 from archive sha256
`d4f418a4148ba4fa0a850cb22b54cd64f1da4ea6569a31cd63ba133e4de8b50c`:

- 4,090,630 vehicle rows parsed; 0 malformed (every row passed all rules,
  including sum(loads) == GVW).
- 1,883 station-days seen; 437 dropped for having fewer than 1,000 spacings
  and 22 by the spacing-calibration fault rule. None was dropped by the
  dominance or distinct-value rules.
- 1,424 station-days kept from 6 sites, UTC dates 2014-01-01..2014-12-30.
  Although the portal calls this a 2014/2015 study, the GVW > 3,500 kg product
  contains 2014 rows only.

| series | samples | values | bytes | sample bytes min / median / max |
|---|---|---|---|---|
| `tii_wim_hgv_axle_load_kg_u16` | 1,424 | 15,421,992 | 30,843,984 | 2,768 / 23,879 / 67,130 |
| `tii_wim_hgv_axle_spacing_mm_u16` | 1,424 | 11,471,391 | 22,942,782 | 2,020 / 17,851 / 50,150 |

Total primary output: 53,786,766 bytes in 2,848 samples.

Value structure. Loads: at least 139 distinct values per sample (median 315), and the most
frequent value covers at most 3.6% of any sample. Spacings: at least 102
distinct values per sample (median 152). The tandem/tridem axle spacing is strongly modal:
1,300 mm is 24.8% and 1,250 mm 11.8% of all spacings, and the most frequent
value covers 25% of the median sample and 33% at most. This is real vehicle
geometry, not a sentinel.
