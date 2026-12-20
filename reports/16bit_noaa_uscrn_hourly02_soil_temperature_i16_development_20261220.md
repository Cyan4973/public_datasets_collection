# NOAA USCRN hourly02 in-situ soil temperature int16 development

## Outcome

Accepted `noaa_uscrn_hourly02_soil_temperature_i16` from the frozen NOAA NCEI USCRN hourly02 all-years snapshot of 2023-07-31.

This is the first in-situ soil temperature family in the local or downstream corpus, at any width. It is distinct from the accepted `noaa_uscrn_subhourly_relative_humidity_u8`, which uses a different product file (subhourly01, 2024 files), a different quantity (relative humidity) and a different width. Two primary series cover two burial depths:
- 10 cm, with a diurnal plus seasonal regime;
- 100 cm, a damped annual wave with long runs of equal tenths.

The depths are never mixed.

## Source and rights

- Source: `https://www.ncei.noaa.gov/pub/data/uscrn/products/hourly02/snapshots/CRNH0203202307310650.zip`
- Bytes: 755,726,569; 3,237 deflate entries `YYYY/CRNH0203-YYYY-<station>.txt` (2000-2023), 6,410,804,516 bytes uncompressed.
- SHA-256: `a3f410f359825cf1196e40372a0711eae13cf7dc50e475480405a94af7134c7e`
- Central-directory SHA-256: `18a5b3de592232f3c626444bca8358b2c206cdfd74af1f4a068b45b368986f03`; `download.sh` also CRC-tests every entry.
- Documentation: `HEADERS.txt` (38-column order) and `readme.txt` (SOIL_TEMP_10 at cols 213-219, SOIL_TEMP_100 at cols 237-243, -9999.0 sentinel), both SHA-256 noted and checked semantically.
- License: U.S. Government work (NOAA/NCEI), public domain under 17 U.S.C. 105. The NCEI ISO record `gov.noaa.ncdc:C00546` carries only a citation request (Palecki et al. 2013, doi:10.7289/V5H13007) and a no-warranty liability disclaimer, with no use restriction.

## Shape and conversion

- Natural record: one station-year hourly02 file for one depth.
- Values: the non-missing hourly values in UTC order. Each is converted from the native one-decimal degC string to exact integer tenths and stored as little-endian int16, with no rescale or rounding.
- Missing hours (`-9999.0`) are dropped, not imputed.
- Selection: a station-year is kept when at least 90% of its calendar-year hours (8,760 or 8,784) are valid.
  - No pre-2010 year qualifies, because the probes were installed in 2009-2011.
  - The partial 2023 files never qualify.
- Fatal checks: malformed lines, values without exactly one decimal, values outside -60..70 degC, mixed WBANNO, and non-increasing or out-of-year timestamps.
- Not collected: the 5, 20 and 50 cm depths.

## Accepted output

| series | samples | stations | years | values | bytes | stored range (tenths degC) | zero hourly deltas |
|---|---|---|---|---|---|---|---|
| `uscrn_soil_temp_10cm_i16` | 1,267 | 116 | 2010-2022 | 11,068,356 | 22,136,712 | -173 .. 592 | 25.6% |
| `uscrn_soil_temp_100cm_i16` | 974 | 92 | 2010-2022 | 8,506,287 | 17,012,574 | -123 .. 372 | 70.0% |

- Total: 2,241 samples, 19,574,643 values, 39,149,286 bytes.
- Sample length: 7,925 to 8,784 values, median 8,755.
- Coverage: 43 / 42 states, including 10 Alaska station-years per depth.
- Strict v2 (driver): verdict OK.
  - 10 cm: best_bf 5.11, gap -1.75%, nearest `local:bike_sharing_uci:bike_casual` at fdist 0.288.
  - 100 cm: best_bf 11.39, gap -1.02%, nearest `tr_ood:gage_height_centift_i16` at fdist 0.253, d_bf 0.115.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py staging/noaa_uscrn_hourly02_soil_temperature_i16`: PASS, no warnings.
- `bash verify.sh`, run by me: passed in 45 s. It re-derives all 2,241 samples byte-exact from the fixed-width columns with integer string arithmetic, independent of build's whitespace split plus Decimal, and checks the selection set, index fields, stored min/max, SHA-256, manifest counts, floors and uniqueness. Samples dominated by one value: 0.
- Bytes (stdlib `struct` over all samples):
  - 10 cm high byte: 0x00 78.2%, 0x01 13.5%, 0xFF 8.2%. int16 is the honest native width.
  - Long constant runs are winter frozen-soil plateaus, for example Kenai 10 cm, 846 h at -0.2 degC. Source rows confirm them.
  - Rare large jumps (48 in total of 15 degC or more) are spurious `0.0` readings present in NCEI's own archive. They are authentic and not conversion errors.
- Rights: I fetched the ISO XML myself. `otherConstraints` contains only the citation and the liability disclaimer. There are no credentials in any script and no personal data.
- Novelty:
  - `novelty.py --type/--instrument/--archive` returns 0/0/0, and the vocabulary has no soil temperature type.
  - The URL and term search shows that no other recipe reads hourly02.
  - Downstream soil families (cov_soil u8, soilgrids clay, tdt_vwc, dea bare-soil) are not temperature.
  - novelty.py `--url` crashes with "Invalid IPv6 URL" on a malformed URL in another recipe. I ran it through a /tmp wrapper that tolerates bad URLs; the tooling bug is worth fixing separately.
- Breadth gap check: the local `noaa_isd_lite:isd_temp` (hourly air temperature, int16 tenths) is absent from the Strict v2 library, so I compared it by hand. Soil 10 cm has delta entropy 3.15 bits against 4.75, and an lzma ratio after delta coding of 5.20 against 3.28. The two are not compression-equivalent.
