# NOAA GFS 0.25-degree global Haines Index (24-h forecast), integer classes, uint8

174 complete **Haines Index** fields (`HINDEX:surface:24 hour fcst`, also called the
Lower Atmosphere Severity Index) from NOAA's Global Forecast System (GFS v16, NCEP FV3)
on the full 1440 x 721 global 0.25-degree latitude/longitude grid. Each field is the
**24-hour forecast of the 00 UTC cycle**, every 10th day from 2021-04-01 to 2025-12-26,
so almost five years and every season are covered.

The Haines Index is a fire-weather class from 2 (very low potential for large,
plume-dominated wildfire growth) to 6 (high potential). The GFS post-processor computes it
over land from the lower-tropospheric temperature lapse rate and dew-point depression,
using the low/mid/high-elevation variant chosen by terrain height. **This is model
forecast output, not an observation.**

Each field is one GRIB2 message (~205 KB of a ~500 MB pgrb2 file), range-fetched from the
public NODD bucket. It is decoded to the integer classes NOAA stores and placed on the full
grid through the message's bitmap. Bitmap-off cells (ocean, Greenland, some high-latitude
cells) get **255**. There is one uint8 sample per field.

## Attribution

Data: NOAA / National Centers for Environmental Prediction (NCEP), Global Forecast System
(GFS), distributed through the NOAA Open Data Dissemination (NODD) program,
`s3://noaa-gfs-bdp-pds` (https://registry.opendata.aws/noaa-gfs-bdp-pds/).

License (AWS Open Data Registry entry `noaa-gfs-bdp-pds.yaml`, re-read 2026-12-21, quoted):
"NOAA data disseminated through NODD are open to the public and can be used as desired.
NOAA makes data openly available to ensure maximum use of our data, and to spur and
encourage exploration and innovation throughout the industry. NOAA requests attribution
for the use or dissemination of unaltered NOAA data. However, it is not permissible to
state or imply endorsement by or affiliation with NOAA. If you modify NOAA data, you may
not state or imply that it is original, unaltered NOAA data."

The bitmap-on values are the unaltered stored classes of the NOAA message, unpacked from
GRIB2 complex packing. The 255 fill on bitmap-off cells is our documented addition.
Nothing here implies NOAA endorsement or affiliation.

## Source and selection

- File per day: `https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.<yyyymmdd>/00/atmos/gfs.t00z.pgrb2.0p25.f024`
  (~500 MB, 743 messages) and its wgrib2-style `.idx` sidecar (~41 KB). The full file is
  never fetched.
- The message is found by the `.idx` **parameter name** `HINDEX`, which must occur exactly
  once with forecast string `24 hour fcst`. It is never selected by message number (it is
  message 525 in every probed file), and the level label is not relied on.
  Byte length = the next line's offset minus this line's offset.
- `discover.sh` resolved the 174 byte ranges on 2026-12-21 into `scripts/plan.tsv`. All
  174 grid days were present. If a grid day's `.idx` returns 404 when the plan is
  re-pinned, the day becomes a `missing` row and is dropped. It is never replaced by
  another day or cycle. Build and verify recompute the date grid (every 10th day from
  2021-04-01 while <= 2025-12-31) and require the plan to list exactly those days.
- SHA-256 is pinned for all 174 messages: 20210401 from the authoring probe, the rest from
  the first full download's `downloads/<id>/messages.tsv` (2026-12-21; offsets and lengths
  re-checked equal to the plan, and the 20210401 hash agreed).
- Download: 174 range GETs totalling 35,649,888 bytes (196,537 .. 211,291 bytes per
  message), plus ~7.2 MB of `.idx` files. Requests are paced 1 s apart and retried,
  because S3 answers bursts with `SlowDown`.
- Window: it starts at the GFSv16 implementation, which introduced the `/atmos/` path;
  HINDEX is absent from the pre-v16 20210301 file. It ends at 2025-12-31. GFS v16 received
  minor upgrades inside the window (v16.3.0 on 2022-11-29, per the registry note). The
  GRIB layout, generating process id 96, R/E/D and the code lattice are asserted identical
  on every message. The same layout was still present in the 2026-12-20 file, so no GFSv17
  switch falls inside the window.

## Decoding and validation

`scripts/gfs_hindex_grib2.py` adapts the pure-stdlib GRIB2 section walker and template-5.3
decoder of the accepted recipe `noaa_hrrr_conus_tcdc_entire_atmosphere_pct_u8`.
For every message it asserts:

- GRIB edition 2, discipline 2 (land surface), centre 7 / subcentre 0, tables 2/1,
  reference time `<date> 00:00`, operational forecast, sections in the order 1,3,4,5,6,7
- section 3 byte-identical to the pinned grid 3.0: 1440 x 721, 90N..90S, 0E..359.75E,
  0.25 deg, scan mode 0x00
- product template 4.0, category 4 / parameter 2 (Haines Index), generating process
  type 2 / id 96 (GFS), forecast time 24 h, surface 1 / 255
- data template 5.3 with R = 2.0, E = 0, D = 0, original type 0, group splitting 1,
  missing-value management 0, spatial differencing order 2 with 1-octet extra descriptors
- an explicit bitmap (indicator 0, 129,780 bytes) whose popcount equals the section-5 point
  count

The group-reference bit count (4 or 5 in probes), group widths and group lengths are read
from section 5 in every message. They are packing parameters that the encoder chooses per
field, not part of the value lattice, so they are not pinned. Every decoded class
2 + X must be in 2..6.

**The bitmap is not constant.** Probes had 416,942 (2021-04-01), 417,005 (2022-01-15),
427,718 (2024-06-01) and 436,513 (2025-12-01) bitmap-on cells. The cells that differ lie
almost entirely poleward of 50 degrees: the Antarctic margin and the Arctic. That is
consistent with a validity mask that depends on sea ice or snow, but we found no NOAA
document stating the rule. Each sample's on-count and bitmap sha256 are recorded in the
index rather than asserted constant. In the realized build all 174 bitmaps are distinct,
with 407,171 (2024-02-25) .. 442,864 (2022-06-15) on cells. Across the 174 grids, 335,807 cells are
always on and 505,376 are on at least once; of the 169,569 cells that switch, 166,795
(98.4%) lie at |latitude| >= 50 degrees.

Output: `samples/<id>/haines_index_class_u8/<yyyymmdd>.bin`, 1,038,240 uint8 values in
**GRIB scan order as stored** (721 rows from 90N to 90S, each with 1440 columns eastward
from 0E). Bitmap-on cells hold the Haines class 2..6, and bitmap-off cells hold 255
(57.3-60.8% of each grid in the realized build; pooled 59.2%).

`verify.sh` (`scripts/verify_hindex.py`) re-derives every sample with its own section walker,
per-value bit reader, two-pass integrator and string-based bitmap expansion, and requires
byte equality with the built sample. It also checks index fields and manifest totals, and
it rejects:

- codes other than 2..6 and 255
- 255 anywhere other than exactly on the bitmap-off cells
- fields with fewer than 4 classes
- duplicate samples
- any grid in which one code (including 255) covers **80% or more** of the cells

## Probe statistics (2026-12-21)

| day | message bytes | on cells | sentinel share | land share of classes 2/3/4/5/6 |
| --- | --- | --- | --- | --- |
| 2021-04-01 | 203,634 | 416,942 | 59.8% | 37.1 / 26.2 / 15.6 / 13.0 / 8.1 % |
| 2022-01-15 | 203,592 | 417,005 | 59.8% | 45.2 / 26.5 / 13.9 / 10.3 / 4.1 % |
| 2024-06-01 | 206,659 | 427,718 | 58.8% | 32.6 / 25.2 / 15.5 / 13.8 / 12.9 % |
| 2025-12-01 | 204,791 | 436,513 | 58.0% | 34.0 / 33.5 / 17.3 / 10.3 / 4.9 % |

The 2024-06-01 class counts {2: 139,570, 3: 107,883, 4: 66,236, 5: 59,066, 6: 54,963}
reproduce the scout's independent decode exactly. Full grids compress to zlib-9 ~0.05 and
xz ~0.05 (0.096 for the land-only stream in the scout probe). Of the four probe days, only
2021-04-01 is on the date grid.

## Realized output (build 2026-12-21)

- 174 samples, 180,653,760 bytes; build and the independent verifier agree byte for byte.
- Group-reference bit count: 4 in 149 messages, 5 in 25.
- Pooled land share of classes 2/3/4/5/6: 34.6 / 29.8 / 15.1 / 12.0 / 8.5 %. Every sample
  has all five classes; class 6 share is seasonal (lowest in northern winter).

## Expected output

174 samples x 1,038,240 bytes = 180,653,760 bytes (one primary series, uint8).

## Relation to other recipes

- `noaa_gfswave_ww3_station_2d_spectra_f32` uses the same bucket, but a different product
  (gfswave station spectra text files, f32). The two recipes share no file.
- The accepted NWP integer fields at 8 bits are HRRR total cloud cover (percent), the NBM
  ceiling probability, NDFD wave height and the ECMWF tpg1 probability. None is a
  fire-weather stability class, and none is a global land-masked field with a sentinel.
- `dwd_cdc_woodland_fire_danger_wbi_level_u8` is a different fire index: a DWD
  station-based, daily forest-stand model, with different geometry.
