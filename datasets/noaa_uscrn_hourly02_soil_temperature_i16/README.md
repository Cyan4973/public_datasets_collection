# NOAA USCRN hourly02 in-situ soil temperature (10 cm, 100 cm), int16 tenths of degC

Hourly average soil temperature measured by the triplicate buried probes of the
NOAA U.S. Climate Reference Network (USCRN/USRCRN), taken from the official
`hourly02` product. The source is the frozen all-stations, all-years snapshot
`CRNH0203202307310650.zip` (2023-07-31), the newest file in `hourly02/snapshots/`.

## Series

| series | source field | regime |
|---|---|---|
| `uscrn_soil_temp_10cm_i16` | `SOIL_TEMP_10` (field 35, cols 213-219) | diurnal plus seasonal cycle |
| `uscrn_soil_temp_100cm_i16` | `SOIL_TEMP_100` (field 38, cols 237-243) | damped annual wave, long runs of equal tenths |

- Exactly two depths are collected. The two regimes differ, so each depth is
  its own series and they are never mixed. The 5, 20 and 50 cm depths are not
  collected.
- A sample is one station-year file (`YYYY/CRNH0203-YYYY-<station>.txt`) for
  one depth. It holds the non-missing hourly values in UTC order (hour-ending
  stamps from YYYY-01-01 01:00 to YYYY+1-01-01 00:00).
- Conversion: the archive writes degC with exactly one decimal. The value x10
  is an exact integer, stored as little-endian int16. No rescaling or
  rounding is done.
- Missing values: `-9999.0` hours are dropped and nothing is imputed.
- Selection: a (depth, station-year) is kept when at least 90% of the
  calendar-year hours (8,760 or 8,784) are valid. This excludes:
  - pre-2009 years, before soil probes were installed;
  - most Alaska stations, which report no soil temperature;
  - stations without a probe at that depth;
  - partial years;
  - the 2023 files, which end on 2023-07-31.

## Scripts

- `download.sh` fetches `HEADERS.txt` and `readme.txt`, then checks the
  38-column layout, the column positions of both depths, and the -9999.0
  sentinel. It fetches the 755,726,569-byte zip with resumable, stall-bounded
  curl, and validates:
  - the size;
  - the SHA-256 of the 278,092-byte central directory, which fixes every
    entry's name, sizes and CRC32;
  - the entry count and total uncompressed size;
  - entry names;
  - the CRC32 of every entry;
  - the line layout of a sample of entries.

  It also checks the pinned full-file SHA-256
  (a3f410f359825cf1196e40372a0711eae13cf7dc50e475480405a94af7134c7e).
- `build.sh` reads every entry with stdlib `zipfile` and parses fields with
  whitespace split and `Decimal`. A value without exactly one decimal is
  fatal, and so are values outside -60..70 degC, mixed WBANNO, and
  non-increasing time. It writes samples, `index/<id>/samples.jsonl` (with
  station, WBANNO, year, missing hours, min/max from the stored int16 and
  SHA-256) and `filtered/<id>/ingest_stats.json` (valid-hour counts for every
  entry and depth).
- `verify.sh` re-derives everything independently from the fixed-width
  columns using integer string arithmetic. It recomputes the selection and
  compares bytes, index fields, stored min/max and hashes. It also checks the
  manifest counts, the floors, non-constancy and payload uniqueness, and
  reports how many samples are dominated by one value.

## License

U.S. Government work (NOAA/NCEI), public domain in the U.S. (17 U.S.C. 105).
The NCEI ISO record `gov.noaa.ncdc:C00546` requests only a citation (Palecki et
al. 2013, doi:10.7289/V5H13007) and carries a no-warranty disclaimer. It states
no use restriction. This is the same basis as the accepted
`noaa_uscrn_subhourly_relative_humidity_u8` recipe.

## Novelty

There is no in-situ soil temperature anywhere in the local or downstream
corpus. The only other USCRN recipe is `noaa_uscrn_subhourly_relative_humidity_u8`,
which differs in product file (subhourly01), quantity (RH) and width (u8).
Subhourly01 has no 10 cm or 100 cm soil temperature.

## Realized scope (build of 2026-12-20)

| series | samples | stations | years | values | bytes | stored range (tenths degC) | zero hourly deltas |
|---|---|---|---|---|---|---|---|
| `uscrn_soil_temp_10cm_i16` | 1,267 | 116 | 2010-2022 | 11,068,356 | 22,136,712 | -173 .. 592 | 25.6% |
| `uscrn_soil_temp_100cm_i16` | 974 | 92 | 2010-2022 | 8,506,287 | 17,012,574 | -123 .. 372 | 70.0% |

That is 2,241 samples and 39,149,286 bytes in total. A sample holds 7,925 to 8,784
values (median 8,755, so the median sample drops 6 missing hours). No station-year
before 2010 qualifies, because the probes were installed in 2009-2011, and the
partial 2023 files never qualify. The scout card's estimate of 2,800 samples was too
high, and the realized counts above are the ones recorded in `manifest.toml`.
