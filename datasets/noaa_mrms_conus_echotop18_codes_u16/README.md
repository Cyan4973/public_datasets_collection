# NOAA MRMS CONUS 18 dBZ Echo-Top Height Mosaics (2024), GRIB2 Codes UInt16

Sixteen complete CONUS NOAA Multi-Radar/Multi-Sensor (MRMS) `EchoTop_18` analysis
fields (0.01 deg, 7000 x 3500 = 24,500,000 points each) from 2024, decoded from
the PNG-packed GRIB2 message (data template 5.41) into the 16-bit integer codes
NOAA stores. Each sample is one field (one GRIB2 message, one `.grib2.gz` object).

- Source: NOAA NODD bucket `s3://noaa-mrms-pds`, prefix `CONUS/EchoTop_18_00.50/`,
  anonymous HTTPS.
- License: NOAA NODD open data. The AWS registry entry says the data "are open to
  the public and can be used as desired". NOAA asks for attribution and forbids
  implying NOAA endorsement. Evidence:
  `https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/noaa-mrms-pds.yaml`.

## Quantity and codes

Physical value = (R + X * 2^E) / 10^D with R = -3000, E = 0, D = 3, which gives
(X - 3000) / 1000 km above mean sea level: the top of the 18 dBZ echo.

| code X | meaning |
| --- | --- |
| 0 (-3 km) | outside radar coverage: a nearly static footprint covering about 33.5% of the grid (ocean, Mexico, Canada) |
| 2000 (-1 km) | inside coverage, no 18 dBZ echo |
| >= 3500 (>= 0.5 km) | echo-top height; maxima around 19-21 km |

No codes fall strictly between 0 and 2000. The NSSL MRMS table pages now answer
HTTP 410, so this mapping was established from the data. On 2024-01-15 21:00 UTC,
code 0 covers the Pacific, Gulf, Atlantic, Mexico and Hudson Bay points and is
absent (0.0%) inside a 35-45N / 105-85W CONUS box. Code 2000 covers 97% of that
box, Kansas, Chicago, Denver and Seattle. GDAL's
`grib2_table_4_2_local_MRMS.csv` names discipline 209 / category 3 / number 44
as `EchoTop_18`, "Echo Top - 18 dBZ", km MSL.

The biggest value share in a field is therefore code 2000. It cannot exceed
about 66.5% because code 0 always takes about 33.5%, so every field stays under
the 80% fill warning. The probe field (2024-01-15) has 65.5% code 2000, 33.5%
code 0, 2,457 distinct codes and a maximum of 21000.

Realized build (16 fields): code 0 takes 33.4-33.9% of each field and code 2000
takes 62.1-65.9%. The largest single-code share is 65.9%. Echo points number
126,692 to 1,113,994 per field, and each field has 1,923 to 5,652 distinct codes.
Most convective fields reach code 22000 (19 km). That looks like a product
ceiling, for example 275 points on 2024-05-21. Echo heights are not uniform on
the 1 m lattice: on 2024-05-21, 62% of echo codes are multiples of 10 and 23% are
whole kilometres (7000, 7500, 8000 ... are the most frequent codes). This is
probably the MRMS echo-top interpolation between radar tilts. It is kept as
stored.

## Selection

For each pinned day, the recipe takes the first object at or after 21:00:00 UTC.
`discover.sh` resolves these keys from the day-prefix listing (`list-type=2`,
continuation tokens followed), and they are pinned with size and MD5 (the S3 ETag)
in `scripts/plan.tsv`.

| day | regime |
| --- | --- |
| 2024-01-15 | winter, arctic outbreak (quiet) |
| 2024-02-09 | winter Gulf Coast convection |
| 2024-03-14 | Ohio Valley severe storms |
| 2024-04-27 | Plains tornado outbreak |
| 2024-05-06 | Oklahoma tornado outbreak |
| 2024-05-21 | Iowa derecho / tornadoes |
| 2024-06-15 | routine summer convection |
| 2024-07-08 | Hurricane Beryl inland |
| 2024-07-15 | Midwest derecho |
| 2024-08-08 | Tropical Storm Debby |
| 2024-09-26 | Hurricane Helene |
| 2024-10-09 | Hurricane Milton |
| 2024-10-20 | autumn drought (quiet) |
| 2024-11-15 | routine autumn |
| 2024-12-15 | routine winter |
| 2024-12-28 | Southeast tornado outbreak |

The regime labels describe the day's weather. At 21:00 UTC a given storm may
not be at its peak. Only one product, one grid, one year and one packing regime
are included. The 16 headers were probed on 2026-12-15 and all are identical:
template 5.41, 16 bits, R -3000, E 0, D 3. Download, build and verify all
assert this regime and fail loudly on any change, so a mid-year MRMS software
upgrade can never be mixed in silently. Sixteen fields (784 MB) keep the output
under the 1 GB cap with margin, at 49 MB per natural record.

## Scripts

- `download.sh` fetches the 16 objects (about 15.8 MB) with resumable curl. For each
  object it checks size, MD5, `gzip -t`, and a full decode against the pinned layout.
- `build.sh` decodes each object into
  `samples/<id>/echotop18_codes_u16/<yyyymmdd-hhmmss>.bin` (row-major 3500 x 7000
  LE uint16, rows north to south). It writes `index/<id>/samples.jsonl`, with
  per-field stats and GRIB parameters, and `filtered/<id>/field_stats.tsv`.
- `verify.sh` runs `scripts/verify_echotop.py`, which re-derives every field with
  an independent GRIB2 walker and a naive per-byte PNG unfilter, and requires
  byte equality. It also checks background semantics, non-degeneracy, the
  stability of the coverage mask, and the manifest totals.
- `scripts/mrms_grib2.py selftest` round-trips synthetic 16-bit grayscale PNGs
  through every filter type (0-4). It runs at the start of download and build.
  The fast decoder also matched the naive reference byte for byte on a real
  field: 46 / 2126 / 1148 / 38 / 142 rows of filter types 0 / 1 / 2 / 3 / 4.
