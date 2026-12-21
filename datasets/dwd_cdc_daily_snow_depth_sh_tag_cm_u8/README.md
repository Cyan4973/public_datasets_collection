# dwd_cdc_daily_snow_depth_sh_tag_cm_u8

DWD Climate Data Center **daily total snow depth** (`SH_TAG`, Schneehöhe
Tageswert, integer cm). Observers read it at the morning term at German
precipitation and climate stations. Source: the quality-controlled
`historical/` annual version of the daily `more_precip` product
(`tageswerte_RR_*_hist.zip`). One uint8 sample per station, in date order.

- Source: <https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/daily/more_precip/historical/>
  (6156 zips, all dated 10-Jun-2026). `recent/` (rolling, overlaps
  historical/) is not used.
- License: CC BY 4.0 (`Terms_of_use.txt`, Status May 2024: "The Creative
  Commons BY 4.0 - Licence "CC BY 4.0" apply."). Attribute Deutscher
  Wetterdienst.
- Product file `produkt_nieder_tag_*.txt`: latin-1, `;`-separated,
  space-padded, header `STATIONS_ID;MESS_DATUM;QN_6;RS;RSF;SH_TAG;NSH_TAG;eor`.
  Only `SH_TAG` is used. Precipitation `RS`, its form code `RSF`, fresh snow
  `NSH_TAG` and the quality level `QN_6` are not mixed in.

## Download scope (u8 regime)

`scripts/discover.py` keeps zips whose station has a current `Stationshoehe`
≤ 600 m in `RR_Tageswerte_Beschreibung_Stationen.txt` and whose name span
(end − begin) is ≥ 30 years. On 2026-12-21 that was **4132 of 6156 zips,
383,867,574 bytes**: 636 stations were skipped for elevation and 1388 for
span. The selection is pinned in `scripts/pinned_files.tsv`. The elevation
cap keeps the mountain stations out: Zugspitze reaches 780 cm and stations
around 1000 m reach 350 cm. With the cap, the remaining stations share one
lowland/upland value regime that fits uint8. Four selected stations have an
empty `Abgabe` column in the station file. Their zips are in the public
listing under the same terms.

## Reporting regimes and the window rule (homogeneity)

Author-phase probes of 24 random selected zips showed three regimes of
`SH_TAG` inside one station file:

- **(a) Snow days only** (early periods; at most stations before 1979, at some
  before 1958/59): winter days carry positive depths and snow-free days are
  `-999`. Zero is never reported, so `-999` means "no snow" as well as
  "missing".
- **(b) Full daily reporting**: `0` is written on every snow-free day all year.
  The start of this regime matches the parameter metadata periods, for
  example the KLIDADIGI re-keyed precipitation data from 1958 and the DWD
  Niederschlagsroutine from 1979.
- **(c) Summer not reported** (from 2012 at some stations, e.g. 00801, 02709):
  May–September is `-999`.

Only regime (b) is one coherent quantity in which the sentinel means
"missing". One rule, applied to every station (`scripts/sh.py`), selects it:

1. A calendar year **fully reports** when it has valid (`≠ -999`) SH_TAG on
   ≥ 90% of its days **and** on ≥ 83 of the 92 June–August days.
2. The kept **window** is the station's longest run of consecutive fully
   reporting years. Ties go to the earliest run. Rows outside the window are
   dropped. The sample is still one station's record: it is not split by
   decade, and nothing is concatenated across gaps.
3. Kept rows stay in file (date) order. SH_TAG is written unchanged as uint8.
   The rare `-999` inside the window becomes **255 in place**. By
   construction this is at most 10% of any kept year, and 0.12% in the
   probes. Absent dates are not inserted.
4. A station is **excluded** (never clamped) when it has no fully reporting
   year, non-increasing dates, an SH_TAG below 0 other than -999, any
   elevation above 600 m in its `Metadaten_Geographie_<id>.txt` history,
   fewer than 3650 valid values in the window, a valid maximum above 254 cm,
   or fewer than 2 distinct values.

The SH_TAG Datenquelle periods that overlap each kept window are written to
the index (`sh_tag_sources_in_window`) and to the stats as bookkeeping. These
are the DWD precipitation routine (~07 MOZ), the eMD routine (~07 MOZ),
KLIDADIGI re-keyed data, Nst(k)/ANKONDA (06 UTC) and the SYNOP-derived
06 UTC term. They all measure the same quantity at nearly the same morning
term, so the rule does not split on them.

Probe result on the 24 zips: all 24 kept. Windows run 13–52 years, starting
from 1946 to 1996 (most in 1958–1979). Samples hold 4,748–18,993 values
(median 10,593). The valid maximum is 170 cm (05054). There are 113 distinct
values, 335 of 275,730 values are 255, and **zeros are 90.8% of the valid
values**.

## Zero dominance

Zeros are genuine measurements. Lowland Germany is snow-free most of the
year, so the share of snow-free days runs from 70% to 99.8% per station
(realized; 81–97% in the probes). The gate did not raise a fill warning. The
signal lies in the winter episodes: onset, build-up after snowfalls, settling
and melt, as runs of slowly changing cm values with observer heaping.
Cutting out winters would split the natural record. The accepted
`nrcs_snotel_hourly_snow_depth_u8` family has the same property.

## Realized output

Build of 2026-12-21 on the 2026-06-10 historical version (details per
station in `filtered/<id>/ingest_stats.json`):

- 4132 stations planned, **3669 kept**, 463 excluded: 107 with no fully
  reporting year, 331 with a thin window (< 3650 valid values), 21 with an
  elevation history above 600 m and 4 constant. No station was excluded for
  a valid maximum above 254, a negative value other than -999 or a date-order
  anomaly.
- 44,921,630 values (= bytes), one uint8 file per station. Samples hold
  3,652–46,751 values (median 10,592). Windows are 10–128 years long. They
  start mostly from 1940 to 1989: 1970s 1253, 1950s 743, 1980s 493, 1940s
  393, 1960s 376, 1990s 305, and 92 before 1940 or from 2000.
- The valid maximum is 175 cm, with 167 distinct valid values.
- 43,131 values are 255 (missing in place), 0.096% overall. The largest
  share in one sample is 5.2%.
- 23,918 dates inside windows (at 717 stations) are absent from the source
  files. They are not inserted.
- Zeros are 89.9% of the valid values; per station from 70.4% to 99.8%,
  median 90.9%.
- `verify.sh` re-derived all 3669 samples byte-identically with the
  independent implementation. `gate.py` passes with no warnings.

## Scripts

- `download.sh` fetches the terms (the CC BY 4.0 text is required), the
  station file and the listing. `scripts/discover.py` re-derives the
  selection and compares it to `scripts/pinned_files.tsv`. Drift stops the
  script unless `ALLOW_LISTING_DRIFT=1`. Zips are fetched resumably
  (`curl -C -`, stall-based speed limit) with an exact size check. Then
  `scripts/validate_zips.py` checks each zip: CRCs, a single product member,
  the exact header, and the station id and field shape of every row. It
  records the sha256 of every zip in `download_inventory.tsv`, because DWD
  publishes no checksums.
- `build.sh` (`scripts/sh.py`) writes
  `samples/<id>/snow_depth_sh_tag_cm_u8/station_<id>.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh` (`scripts/verify_sh.py`) re-derives every sample independently
  (csv module, date ordinals, header-name lookup) under the same rules. It
  checks bytes, sha256, index sizes, min/max and missing counts, and the
  manifest totals. It rejects constant samples, samples with more than 10%
  255, fewer than 30 distinct values across the family, and a zero share of
  99% or more.
- Both implementations were cross-checked on the 24 real probe zips
  (identical bytes) and on 11 synthetic zips. The synthetic zips cover the
  old regime, run ties, summer gaps, valid max > 254, negative values,
  duplicate dates, elevation history and constant series. Both gave the same
  keep/exclude decisions and identical bytes.

## Relation to other recipes

- DWD CDC siblings in the corpus: `dwd_cdc_hourly_total_cloud_cover_okta_u8`,
  `dwd_cdc_hourly_present_weather_ww_code_u8`,
  `dwd_cdc_hourly_cloud_layer1_genus_code_u8`,
  `dwd_cdc_hourly_sunshine_duration_u8`,
  `dwd_cdc_subdaily_state_of_ground_code_u8`,
  `dwd_cdc_woodland_fire_danger_wbi_level_u8`,
  `dwd_cdc_grids_germany_daily_frost_depth_cm_u8`,
  `dwd_cdc_derived_soil_daily_grass_topsoil_moisture_nfk_u8` (and
  `dwd_radolan_rw_precip_i16`). None uses the `daily/more_precip` product.
  This recipe is a different quantity, a physical snow depth in cm with a
  long-run seasonal structure, not a code, okta, duration or index. The
  sub-daily state-of-ground code has snow-cover classes (7/8/9) but no
  depth.
- Other snow depth: `nrcs_snotel_hourly_snow_depth_u8` (US SNOTEL ultrasonic
  sensors, hourly, inches, mountain sites; scout probe fdist 0.615) and
  `noaa_ghcn_daily_snwd_by_station` (59 US stations, int16 mm). Neither
  covers DWD stations, and neither is a manual daily cm series of
  lowland/upland stations.
