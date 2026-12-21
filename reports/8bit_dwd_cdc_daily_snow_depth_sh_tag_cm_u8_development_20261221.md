# DWD CDC daily snow depth (SH_TAG) uint8 development

## Outcome

Accepted `dwd_cdc_daily_snow_depth_sh_tag_cm_u8`. The series is the observer-measured daily total snow depth on the ground (`SH_TAG`, Schneehöhe Tageswert, integer cm) at German DWD precipitation and climate stations at or below 600 m. It comes from the quality-controlled `historical/` annual version (2026-06-10) of the CDC daily `more_precip` product.

This is the first DWD daily `more_precip` recipe and the first manual daily cm snow-depth station family in the local corpus. The 8-bit snow-depth modality already exists through `nrcs_snotel_hourly_snow_depth_u8` (hourly ultrasonic sensors, inches, US mountain sites), so the novelty is labelled new content in a known modality. Strict v2 measured the family as novel (OK).

## Source and rights

- Source: `https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/daily/more_precip/historical/tageswerte_RR_<id>_<begin>_<end>_hist.zip`.
- Version: 6156 zips, all dated 10-Jun-2026.
- Download scope: 4132 zips, 383,867,574 bytes. A zip is selected when its station's current `Stationshoehe` is ≤ 600 m and its name span is ≥ 30 years.
- Pinning: `scripts/pinned_files.tsv` pins name and size. `download.sh` re-derives the selection and refuses drift.
- Checksums: DWD publishes none, so a sha256 inventory is written after semantic validation (CRC, single product member, exact header, station id and field shape of every row).
- License: CC BY 4.0. `Terms_of_use.txt` (sha256 `85a0a5765c179c025c664603f76a5c27584cd716a4ae332c8147a111ea39ae73`, Status May 2024) reads: "The Creative Commons BY 4.0 - Licence "CC BY 4.0" apply." Attribute Deutscher Wetterdienst.
- Station availability: 4128 selected stations are marked `Frei` in the station list. The other 4 have an empty Abgabe column, and none are restricted.

## Shape and conversion

- **Natural record:** one station's daily record (`produkt_nieder_tag_*.txt`, column `SH_TAG`) in date order, one uint8 file per station.
- **Window rule:** one deterministic rule per station keeps the longest run of consecutive calendar years in which at least 90% of days, and at least 83 June–August days, carry a value. Ties go to the earliest run.
  - This keeps the full-daily-reporting regime, where snow-free days are reported as 0.
  - It drops the early snow-days-only regime, where snow-free days were coded −999.
  - It drops the post-2012 regime at some stations, where May–September is not reported.
- **Values:** stored unchanged as uint8. The only substitution is the source sentinel −999, written as 255 in place inside the window. Absent dates are not inserted; they are counted per station in the index field `absent_days_in_window`.
- **Exclusions, never clamped:** no fully reporting year, any `Metadaten_Geographie` elevation above 600 m, fewer than 3650 valid values, valid maximum above 254, or constant output. The other columns (`RS`, `RSF`, `NSH_TAG`, `QN_6`) are not used.

## Accepted output

- Stations planned: 4132. Kept: **3669**. Excluded: 463.
  - 107 with no fully reporting year
  - 331 with a thin window
  - 21 with an elevation history above 600 m
  - 4 constant
- Primary values and bytes: **44,921,630** (uint8)
- Values per sample: minimum 3,652, median 10,592, maximum 46,751
- Window length: 10–128 years, median 29
- Window start decades:
  - 1970s: 1253
  - 1950s: 743
  - 1980s: 493
  - 1940s: 393
  - 1960s: 376
  - 1990s: 305
  - other decades: 106
- Valid range: 0–175 cm, 167 distinct valid values
- Missing (255): 43,131 values, 0.096% overall, at most 5.2% in one sample
- Absent dates inside windows: 23,918, at 717 stations, at most 152 per station
- Zero share of valid values: 0.899 overall, from 0.704 to 0.998 per station
- Strict v2: OK.
  - Nearest family: `tr_train:power_kitchen`, fdist 0.266, d_bf 1.02, c_top3 1.19
  - best_bf 11.01 with top operation `zl.sparse_num`, gap_pct −0.89
  - No redundant series, sibling clones or interleave warnings
  - Fill warning: mode share 0.954, justified below

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I ran `verify.sh` myself (2 min 20 s). It re-derived all 3669 samples byte-identically with the independent csv-module verifier, and checked sha256, index min/max and missing counts, and the manifest totals. `build.sh` reads only local files.
- **Bytes:** stdlib inspection of all no-gap stations, using date-mapped positions. The non-zero share by month is:

  | Month | Non-zero share |
  |---|---|
  | Jan | 0.394 |
  | Feb | 0.363 |
  | Mar | 0.144 |
  | Apr | 0.020 |
  | May | 0.0005 |
  | Jun–Sep | 0.000 |
  | Oct | 0.001 |
  | Nov | 0.077 |
  | Dec | 0.237 |

  - This is the expected physical seasonality.
  - Six random stations show realistic winter episodes: onset, build-up after snowfall, settling and melt, with some 5/10 cm heaping.
  - The 255 values cluster in November–March, so they are true missing observations rather than coded snow-free summers.
- **Fill warning:** zeros are explicitly reported snow-free days. The window rule only keeps years in which summer days carry values, so zero is never a sentinel. Precedent: the NCEI HPD hourly precipitation family was accepted at mode share 0.96.
- **Near-duplicates:** a date-aligned 7-day-signature scan across all 3669 stations found one co-located duplicate pair: 03987 Potsdam and 03988 Potsdam (Säkularstation). They share 98% of snow sequences, which is 39,080 bytes or 0.09% of the family. That is too small to need a repair. No other pair exceeds a 0.42 shared fraction, and no two samples share a sha256.
- **Rights:** I opened the local `Terms_of_use.txt` and the hash matches the manifest. No credentials appear in any script, and the data contain no personal information.
- **Novelty:** no manifest references `daily/more_precip`, `tageswerte_RR` or `SH_TAG`. `novelty.py --url` crashed on a malformed URL in another recipe, so I grepped the manifests directly. The terms, vocabulary and type/instrument/archive checks show no repeat.
- **Minor doc nit:** the README says "the gate did not raise a fill warning". That is true of `gate.py`, but the driver's Strict v2 check did raise one, and it is justified above.
