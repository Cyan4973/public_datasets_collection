# NOAA HRRR CONUS total cloud cover (entire atmosphere), integer percent, uint8

Ninety-two complete analysis fields of **total cloud cover of the entire atmospheric
column** (`TCDC:entire atmosphere:anl`) from NOAA's High-Resolution Rapid Refresh model
(HRRR v4, 3 km convection-allowing NWP) on the 1799 x 1059 Lambert-conformal CONUS grid.
The cycle is 18 UTC and the forecast hour is 0. The days are every 4th day from
2024-01-01 to 2024-12-30, so every season is covered. Each field is one GRIB2 message,
range-fetched from the public NODD bucket and decoded to the integer percent codes NOAA
stores (0 = clear, 100 = overcast). There is one uint8 sample per field.

## Attribution

Data: NOAA / NCEP / Global Systems Laboratory, High-Resolution Rapid Refresh (HRRR)
model, distributed through the NOAA Open Data Dissemination (NODD) program,
`s3://noaa-hrrr-bdp-pds` (https://registry.opendata.aws/noaa-hrrr-pds/).

License (AWS Open Data Registry entry `noaa-hrrr-pds.yaml`, quoted):
"NOAA data disseminated through NODD are open to the public and can be used as desired.
NOAA makes data openly available to ensure maximum use of our data, and to spur and
encourage exploration and innovation throughout the industry. NOAA requests attribution
for the use or dissemination of unaltered NOAA data. However, it is not permissible to
state or imply endorsement by or affiliation with NOAA. If you modify NOAA data, you may
not state or imply that it is original, unaltered NOAA data."

The samples are the unaltered stored integers of the NOAA message, unpacked from GRIB2
complex packing. They are not rescaled, reprojected or reordered. Nothing here implies
NOAA endorsement.

## Source and selection

- File per day: `https://noaa-hrrr-bdp-pds.s3.amazonaws.com/hrrr.<yyyymmdd>/conus/hrrr.t18z.wrfsfcf00.grib2`
  (~150 MB, 170 messages) and its wgrib2-style `.idx` sidecar.
- The message is found by the **exact** `.idx` variable/level/forecast string
  `TCDC:entire atmosphere:anl`, never by message number. In 2024 it is message 116.
  The neighbouring messages are `TCDC:boundary layer cloud layer`, `LCDC`, `MCDC`,
  `HCDC` and `HGT:cloud ceiling`, which is why the level string must match exactly.
  Byte length = the next line's offset minus this line's offset.
- `discover.sh` resolved the 92 byte ranges on 2026-12-20 into `scripts/plan.tsv`.
  All 92 grid days were present. If a grid day's `.idx` returns 404 when the plan is
  re-pinned, the day is written as a `missing` row and dropped. It is never replaced
  by another day or cycle. Build and verify recompute the date grid and require the
  plan to list exactly those days.
- The SHA-256 of all 92 messages is pinned in `scripts/plan.tsv`: 3 from authoring
  probes (reproduced by the first full download), the other 89 from that download's
  `downloads/<id>/messages.tsv` (2026-12-20).
- Download: 92 range GETs totalling 83,207,117 bytes (689,340 .. 1,082,945 bytes per
  message), plus 830,805 bytes of `.idx` files.
- Excluded on purpose: the other cloud layers (boundary layer, low, middle, high) and
  SNOWC, plus all other cycles, forecast hours and fields.

## Decoding and validation

`scripts/hrrr_tcdc_grib2.py` copies the pure-stdlib GRIB2 section walker and template-5.3
decoder of the accepted recipe `noaa_hrrr_conus_sfc_cape_grib_codes_u16` and re-pins them.
For every message it asserts:

- GRIB edition 2, discipline 0, centre 7 (NCEP), reference time `<date> 18:00`, sections
  in the order 1,3,4,5,6,7
- grid template 3.30, Nx = 1799, Ny = 1059, the fixed HRRR projection, 3 km spacing,
  scan mode 0x40
- product template 4.0, category 6 / parameter 1 (TCDC), forecast time 0 h, first fixed
  surface 10 (entire atmosphere), second surface 255
- data template 5.3 with R = 0, E = 0, D = 0, group splitting 1, missing-value
  management 0, spatial differencing order 2 with 2-octet extra descriptors
- bitmap indicator 255 (no bitmap)

The group-reference bit count, group widths and group lengths are read from section 5 in
every message. They are not hardcoded: the bit count was 9 in all probes. The sum of
group lengths must equal 1,905,141. The decoder unpacks the groups MSB-first, adds hmin,
restores h1/h2 and integrates the order-2 differences X[i] = d[i] + 2X[i-1] - X[i-2].
Every code must be in 0..100.

Output: `samples/<id>/tcdc_entire_atmosphere_pct_u8/<yyyymmdd>.bin`, 1,905,141 uint8
values in **GRIB scan order as stored** (scan mode 0x40: 1059 rows from south to north,
each with 1799 columns from west to east). Physical value = X %.

`verify.sh` (`scripts/verify_tcdc.py`) re-derives every sample with its own section
walker, per-value bit reader and two-pass integrator, and requires byte equality with the
built sample. It also checks index fields and manifest totals, and it rejects:

- fields outside 0..100 or not spanning 0..100
- fields with fewer than 50 distinct codes
- duplicate samples
- any field in which a single code covers **80% or more** of the grid. Overcast (100)
  reached 40% of a field in the scout probes and 51.6% in the full build.

## Probe statistics (2026-12-20)

| day | message bytes | clear (0) | overcast (100) | distinct |
| --- | --- | --- | --- | --- |
| 2024-01-01 | 955,446 | 14.0% | 27.0% | 101 |
| 2024-07-15 | 1,035,117 | 24.0% | 19.6% | 101 |
| 2024-12-30 | 775,044 | 23.0% | 34.5% | 101 |

Pooled over the three days: 0 = 20.3%, 100 = 27.0%, 50 = 1.7%, 97-99 = 5.1%,
1-99 = 52.6%. The histogram is bimodal, with partial cover along cloud edges.

## Realized statistics (full build, 2026-12-20)

All 92 grid days present; every field has all 101 codes and nbits = 9.
Per field: clear (0) 4.3% .. 42.8%, overcast (100) 9.9% .. 51.6%, largest single-code
share 51.6% (below the 80% rejection threshold). Pooled: 0 = 22.7%, 100 = 24.4%,
50 = 1.2%, 97-99 = 6.7%, 1-99 = 52.9%.

## Expected output

92 samples x 1,905,141 bytes = 175,272,972 bytes (one series, uint8).

## Relation to the CAPE recipe

The accepted `noaa_hrrr_conus_sfc_cape_grib_codes_u16` uses the same bucket but a
different variable (CAPE), cycle (t21z), date set (summer 2024 daily) and width (u16).
The two recipes share no source byte range.
