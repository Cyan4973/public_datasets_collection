# SDO/EVE ESP Level 1 v008 — CH_30 (He II 30.4 nm band) EUV irradiance, float32

Whole-Sun extreme-ultraviolet irradiance in the 27.16-33.8 nm band of the
EUV SpectroPhotometer (ESP) of the Extreme ultraviolet Variability Experiment
(EVE) on NASA's Solar Dynamics Observatory, at 0.25 s cadence. ESP is a
transmission-grating photodiode spectrometer. The CH_30 band is dominated by
the He II 30.4 nm chromospheric line. The product is LASP SPOC Level 1, version
008 (reprocessed 2025).

- **Natural record:** one UTC-day file `esp_L1_YYYYDDD_008.fit.gz`, a gzip FITS
  file with an empty primary HDU and one BINTABLE `ESP_L1` (126-byte rows, 32
  columns, about 345,500 rows/day). One sample is the full `CH_30` column of
  one day, in row (time) order.
- **Selection:** the 15th of every month from 2010-05 to 2026-11, 199 days
  across solar cycles 24 and 25. The rule was fixed before looking at the data
  and is resolved by `discover.sh`; all 199 days exist. One 15th is
  replaced by the nearest day: 2022-09-15 becomes 2022-09-14, because
  `esp_L1_2022258_008` is a leftover of the older product generation. It was
  created 2023-10-06 and has 128-byte rows, `EXTNAME='ESP'`, a float FILTER
  column and no TUNIT cards. All other selected files come from the June 2025+
  reprocessing (126-byte rows, `EXTNAME='ESP_L1'`). The decoder accepts only
  the current generation. Mixing the two would risk a calibration seam.
- **Output:** `samples/<id>/eve_esp_ch30_heii_irradiance_f32/YYYYMMDD.f32`,
  raw little-endian IEEE float32, about 1.38 MB/day. Realized: 192 samples,
  264,558,372 bytes, 66,139,593 values (199,123..345,600 per day).

## Conversion

The stored big-endian float32 cells are byte-swapped; the bit patterns are
unchanged. Column offsets come from the TFORM list. The recipe asserts:
`NAXIS1 = 126`, `TTYPE8 = 'CH_30'`, `TFORM8 = 'E'`, `TUNIT8 = 'W m^-2'`,
`VERSION = 008`, `EXTNAME = ESP_L1`, `INSTRUME = EVE_ESP`. It also checks the
file length/padding, YEAR/DOY = file date, and a strictly increasing
`TAI_SECONDS`.

## Missing values

The product fill value `-1.0` is kept in place, so each sample keeps the
file's native row lattice. Fill marks:

- non-primary filter positions (dark/calibration cycles, about 0.3%/day);
- SDO eclipse-season rows near the equinoxes (up to about 5%/day).

Day policy, applied by both build and verify: drop a day with more than 20%
fill or non-finite rows, fewer than 1,000 rows, or fewer than 100 distinct
valid values. Seven of the 199 inventory days exceed 20% fill and are dropped:
2010-07-15, 2014-01-15, 2015-04-15, 2020-01-15, 2025-01-15, 2025-10-15 and
2026-07-15 (20.8-31.8% fill). On the 192 kept days, fill is 0.86% of all values
and at most 6.94% on any single day. Time gaps are not padded. Index rows record `fill_count`,
`nan_count`, `inf_count` and `missing_fraction`.

Probe days:

| day | rows | fill | distinct valid | xz ratio |
|---|---|---|---|---|
| 2010-05-15 | 345,447 | 1,168 | 46,437 | 4.77 |
| 2014-03-15 (eclipse season) | 345,451 | 17,109 | 25,427 | 5.70 |
| 2026-11-15 (2026 dropouts) | 199,123 | 1,488 | 27,659 | 4.91 |

No NaN appeared on any probe day.

## Homogeneity

The series has one instrument, one band, one processing version, one cadence
and one unit. The other ESP bands (CH_18, CH_26, CH_36), the quad diode and
the dark diode come from the same file and are deliberately excluded as
sibling channels. The primary filter position changes over the mission
(FILTER 3 in early years, 2 in 2026); the CH_30 calibration absorbs this, and
the values stay in the same W m^-2 regime.

## Scripts

- `discover.sh` resolves the selection from the year listings and pins sizes
  by HEAD into `files.tsv`. It is metadata only; LASP rate-limits bursts with
  HTTP 429, so requests are paced.
- `download.sh` fetches the 199 files serially into resumable `.part` files.
  It promotes a file only at the pinned size (and SHA-256 where pinned), then
  fully decodes every file. The total is 2,001,338,826 bytes. Files of earlier
  selections that are no longer declared are removed from the download directory.
- `build.sh` runs `scripts/esp_ch30.py build`, which writes the samples,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh` runs `scripts/verify_esp.py`. It is an independent decoder: its
  own card scanner, offset derivation and per-row byte reversal. It
  byte-compares every sample, re-applies the day policy, checks the index and
  the manifest counts, and rejects samples whose top value reaches 80%.
- `scripts/selftest_esp.py` is a synthetic FITS round-trip for both decoders,
  including fill, a NaN payload and bad-header rejection.

## License

The data is CC0 under the NASA Science Data license for NASA-led missions
(https://science.data.nasa.gov/about/license). The file headers carry no
restrictive notice and state "SDO Mission scientific and model results are
open to all". The SDO data rules ask for acknowledgement: "Courtesy of
NASA/SDO and the EVE science team"; ESP reference doi:10.1007/s11207-009-9485-8;
product version 008.
