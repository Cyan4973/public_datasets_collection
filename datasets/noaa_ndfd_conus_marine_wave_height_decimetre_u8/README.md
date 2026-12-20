# NOAA NDFD CONUS marine significant wave height, GRIB2 decimetre codes (uint8)

115 complete NWS National Digital Forecast Database (NDFD) significant-wave-height
forecast fields on the 2145 x 1377 CONUS 2.5 km Lambert-conformal grid, one per
pinned day (every 8th day, 2024-06-01 .. 2026-11-30). Each sample is the integer
code field X stored in the GRIB2 message (wave height = X / 10 m), with the GRIB
primary missing value (land / non-marine cells, ~66.4% of the grid) as 255.

## Source

- Bucket: `s3://noaa-ndfd-pds` (NOAA Open Data Dissemination, anonymous HTTPS,
  not requester-pays), `wmo/waveh/<yyyy>/<mm>/<dd>/YKUZ98_KWBN_<yyyymmddHHMM>`.
- YKUZ98 = CONUS waveh, days 1-3: each file concatenates 48 WMO bulletins
  (`YKUB01`, `YKUB02`, ...), each one GRIB2 message with one full CONUS field for
  one valid time. About two issuances per hour, ~10-12 MB each.
- Sample = bulletin `YKUB01` (valid 01:00 UTC, 30-minute projection from the
  00:30 UTC reference) of the first YKUZ98 file of the day (issued 00:16-00:20
  UTC) whose first bulletin is YKUB01.
- License (registry entry `noaa-ndfd.yaml`): "NOAA data disseminated through NODD
  are open to the public and can be used as desired. ... NOAA requests
  attribution for the use or dissemination of unaltered NOAA data."

## File framing (verified)

```
****0012048462****\n          file length
YKUZ98 KWBN 150019\r\r\n      outer heading
****0000253524****\n          bulletin length = GRIB length + 21
YKUB01 KWBN 150019\r\r\n      bulletin heading
GRIB ... 7777                 one GRIB2 message (length in section 0)
****...****\nYKUB02 ...       next bulletin
```

`download.sh` range-GETs bytes `0..prefix_len-1` (80-byte prefix + the first GRIB2
message, ~200-290 KB, ~28 MB in total). Keys and `prefix_len` are pinned in
`scripts/sources.tsv`, produced by `discover.sh` from the S3 day listings and 1 KB
header range requests. That avoids guessing timestamps.

## Decoding

`scripts/ndfd_grib2.py` (pure stdlib) asserts the layout: section 3 byte-identical
to the NDFD CONUS 2.5 km grid, section 4 byte-identical to the waveh 10/0/5
30-minute product, R = 0, E = 0, D = 1, missing management 1, no bitmap. It then
decodes GRIB2 complex packing:

- NDFD's encoder picks the data template per message. 113 of the 115 pinned
  messages use **5.3** (order-2 spatial differencing) and 2 use **5.2** (no
  differencing): 2025-05-27 and 2025-09-24. Both templates losslessly encode the
  same integer lattice (identical R/E/D), so both are accepted, and the template
  is recorded per sample. The screener asked for 5.3 only, but that would have
  dropped two dates for an encoder choice that does not change the data.
- Primary missing values follow g2clib `comunpack`: in a width-w group, a packed
  value of 2^w-1 is missing. A width-0 group whose reference is 2^nbits-1 is
  all missing. Spatial differencing runs over the non-missing values only.
- The self-tests round-trip 64 (build) and 16 (verify) synthetic fields through
  a test-only 5.2/5.3 encoder. The fields mix interleaved missing points,
  all-missing groups and fields with no missing points. On real bulletins the
  build decoder and the independent verify decoder agree byte for byte.

Output: the 2,953,665 codes in **native GRIB scan order**. Scan mode 0x50 means
rows run south to north and adjacent rows alternate direction (boustrophedon:
even rows west to east, odd rows east to west). Probes confirm this: the land mask
agrees between adjacent rows 99.6% of the time with odd rows reversed, versus
75% when read naively. The NODD registry entry warns about this scan pattern too.
Rows are not reordered and nothing is cropped: the marine region stays inside the
full grid, with 255 elsewhere.

## Regime choice (why June 2024 onward)

Probes over 2023-2026 found two regimes. Every field up to about early April 2024
has ~80 persistent spurious codes, up to 274 dm (beyond uint8 and physically
implausible), along a fixed streak off Mexico, plus a marine mask with 66.61%
missing. From mid-2024 on, fields are clean (per-field max 21-104 dm in the
build) and the mask is 66.36% missing (66.50% on 2025-05-03 only). The recipe uses only the clean regime. It does not
clip or remap the older fields. The build asserts that every valid code is < 255.

## Scope

- 115 samples x 2,953,665 values = 339,671,475 bytes (uint8).
- Grid day 2024-06-25 had no YKUB01-first YKUZ98 file (an upstream gap: that
  day's files start at YKUB05/YKUB16...), so 2024-06-26 is used. Every other date
  is on the 8-day grid.

## Scripts

- `discover.sh`: re-pinning helper (listings + 1 KB header range GETs).
- `download.sh`: range-GET, size/sha/framing checks, full semantic decode per
  bulletin, writes `downloads/<id>/bulletins.tsv` with realized sha256.
- `build.sh`: self-test, decode, write samples, `index/<id>/samples.jsonl` and
  `filtered/<id>/field_stats.tsv`.
- `verify.sh`: independent re-derivation, byte equality, index/manifest/scope
  checks, non-degeneracy (missing < 80%, >= 3 distinct valid codes, no
  duplicates).

All 115 sha256 values are pinned in `sources.tsv`: 6 from authoring probes (the
first download reproduced them) and 109 copied from the first download's
`bulletins.tsv`.

## Breadth evidence

An early Strict v2 gate ran on 12 probe fields from the clean regime and returned
`STRONG`. The nearest family is `noaa_goes_abi_flood_dcom_water_detection_u8`
at fdist 0.409. Mode share was 0.657, with no fill warning. No ndfd / waveh /
wave-height recipe exists in `datasets/` or `attempts/dataset_status.tsv`.
