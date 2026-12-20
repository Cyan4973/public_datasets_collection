# NOAA NDFD CONUS marine significant wave height uint8 development

## Outcome

Accepted `noaa_ndfd_conus_marine_wave_height_decimetre_u8`. It holds 115 complete National Digital Forecast Database (NDFD) significant-wave-height forecast fields on the 2145 x 1377 CONUS 2.5 km Lambert-conformal grid, stored as the native GRIB2 integer decimetre codes.

NDFD is the first source of its kind in the corpus: official NWS gridded forecasts, edited by forecasters and blended with the NBM. No local recipe or registry row covers NDFD or forecast wave height. Downstream, the same physical quantity exists only as NDBC buoy point time series (`ndbc_wvht`, 64-bit). That is in-situ measurement material, not a forecast raster. The novelty label is therefore `new_source`, not the card's `new_quantity`.

## Source and rights

- Source: the NOAA Open Data Dissemination bucket `s3://noaa-ndfd-pds`, at `wmo/waveh/<yyyy>/<mm>/<dd>/YKUZ98_KWBN_<yyyymmddHHMM>`. It is reached by anonymous HTTPS and is not requester-pays.
- Selection: on each pinned day, the first YKUZ98 file (CONUS days 1-3) whose first bulletin is YKUB01. Only bytes `0..prefix_len-1` are fetched: the 80-byte WMO/AWIPS prefix plus exactly one GRIB2 message, 200-290 KB of a ~11 MB file.
- Pinned objects: 115 keys, each with `prefix_len` and SHA-256, in `scripts/sources.tsv`. The download totals 27,896,794 bytes.
- License: AWS Open Data Registry `noaa-ndfd.yaml`, which covers `arn:aws:s3:::noaa-ndfd-pds`: "NOAA data disseminated through NODD are open to the public and can be used as desired ... NOAA requests attribution for the use or dissemination of unaltered NOAA data." This is the same text as the accepted `noaa_hrrr_conus_sfc_cape_grib_codes_u16`.

## Shape and conversion

Each natural record is one WMO bulletin: a single GRIB2 message holding one full CONUS field for one valid time (YKUB01, valid 01 UTC, 30-minute projection). The decoder asserts the layout:
- the WMO framing is `YKUZ98 KWBN` / `YKUB01 KWBN`;
- section 3 is byte-identical to grid 3.30, 2145 x 1377, scan mode 0x50;
- section 4 is byte-identical to product 4.0 for parameter 10/0/5 at 30 min;
- R = 0, E = 0, D = 1, missing management 1, and no bitmap is present.

The decoder then removes complex packing, following g2clib `comunpack`:
- in a width-w group, an all-ones value marks a missing point;
- a width-0 group whose reference is 2^nbits-1 is entirely missing;
- for template 5.3, order-2 spatial differencing is integrated over the non-missing values only.

The stored integer X (wave height = X/10 m) is written as uint8, with missing points (land and non-marine cells) as 255. Nothing is rescaled, clipped, cropped or reordered. Samples keep native GRIB scan order 0x50: rows run south to north, alternate rows reverse direction (boustrophedon), and this is documented in `sample_axes`.

113 fields use template 5.3 and 2 use 5.2 (2025-05-27 and 2025-09-24). Both carry the same integer lattice.

NDFD fields from before about April 2024 carry roughly 80 spurious codes up to 274 and a slightly different mask. That regime is excluded rather than clipped.

## Accepted output

- Samples: 115 (every 8th day from 2024-06-01 to 2026-11-30; 2024-06-26 replaces 2024-06-25 because of an upstream gap)
- Values per sample: 2,953,665 (1377 x 2145)
- Primary values and bytes: 339,671,475
- Download bytes: 27,896,794
- Missing fraction: 0.6636 in 114 fields, 0.6650 on 2025-05-03
- Per-field maximum code: 21-104 dm
- Valid codes on the 3-dm (integer-feet) lattice: 88.3%
- Most frequent valid codes: 12, 15, 9, 18, 6, 21, 3, 24
- Aggregate decoded SHA-256 (samples concatenated in date order): `d9dcf3f12ce54f51b7ed38f22965bb97db3669dfe9499fd81d72e87958e20a04`
- Strict v2: STRONG, best_bf 47.43, top op `zl.delta_int`, gap_pct 5.73. Nearest family is `noaa_goes_abi_flood_dcom_water_detection_u8` at fdist 0.408, not a clone. No redundant series, siblings, fill warnings or interleave warnings.

## Judge checks

- `gate.py` passed with no warnings. I ran `verify.sh` myself and it passed: the selftest, a byte-for-byte match with the independent bit-reader decoder on all 115 fields, and the index, manifest and scope checks.
- `build.sh` uses only local `.data` files and makes no network calls. Pinned `prefix_len` values sum to exactly the on-disk bulletin bytes, and all 115 SHA-256 values are pinned. No credentials appear in any script.
- I reviewed both decoders against g2clib `comunpack` semantics: missing-value rules, differencing over non-missing values, sign-magnitude descriptors, and group length and width references. No external GRIB tool is installed, so the physical checks below serve as the decode check.
- Valid codes are 3, 6, ..., 30, then 34, 37, 40, 43: integer feet converted to decimetres. This confirms the decode.
- Read boustrophedon, adjacent rows agree on 99.6% of the mask and 95.7% of values; read naively the figures are 73% and 5.6%.
- The 104 dm maximum (2025-10-02) is a coherent area of 33,996 cells >= 7 m at the Atlantic edge of the grid; no high cell lacks a neighbour within 10 dm. The spike scan found 0-8 isolated spikes per sample.
- The land and marine mask is fixed: 0-207 cells differ across samples. Samples 8 days apart share a median of 20.7% of valid values (max 45%), and there are no duplicate hashes.
- I fetched the registry license YAML myself; it covers the exact bucket.
- `novelty.py` (URL host and terms, `--type/--instrument/--archive`, vocabulary): no NDFD or forecast-wave-height family. Downstream `ndbc_wvht` is buoy point series of the same quantity, hence the label `new_source`.
