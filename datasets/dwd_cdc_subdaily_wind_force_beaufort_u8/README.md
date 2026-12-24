# dwd_cdc_subdaily_wind_force_beaufort_u8

DWD Climate Data Center **wind force on the Beaufort scale** (`FK_TER`,
"Terminwerte der Windstaerke", unit Bft), reported three times a day at
German climate stations. Source: the quality-controlled `historical/` annual
version of the sub-daily `wind` product. One uint8 sample per station. A
single rule restricts the samples to the DWD three-term climate lattice from
1936 on.

- Source: <https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/subdaily/wind/historical/>
  (1147 zips, 180,206,829 bytes, all dated 11-Jun-2026; the listing of
  2026-12-24 is pinned in `scripts/pinned_files.tsv`). `recent/` (236
  rolling zips that overlap historical/) is not used.
- License: CC BY 4.0 (`Terms_of_use.txt`, Status May 2024, sha256
  `85a0a576…`: "The Creative Commons BY 4.0 - Licence "CC BY 4.0" apply.
  For detailed information see https://www.dwd.de/copyright"). Attribute
  Deutscher Wetterdienst. This is the same terms file the accepted DWD CDC
  recipes cite.
- Product rows: `STATIONS_ID;MESS_DATUM;QN_4;DK_TER;FK_TER;eor`. Only
  `FK_TER` is emitted. `DK_TER` (direction in degrees) is not used: its
  lattice mixes 8-point and 16/32-point wind roses across stations.

## Values

Beaufort numbers 0..12 (0 calm … 6 strong breeze … 8 gale … 12 hurricane
force), stored unchanged. The probes (56 stations, 2.26 M kept values) found
the distribution unimodal around Bft 2, with these shares: 0 8.4%, 1 25.7%,
2 27.2%, 3 21.3%, 4 11.1%, 5 4.3%, 6 1.4%, 7 0.39%, 8 0.11%, 9 0.025%, plus
a few 10–12.

## Why this selection (homogeneity)

Every zip carries `Metadaten_Parameter_fk_termin_<id>.txt`, which assigns
each FK_TER period a *Datenquelle* (process). The author-phase probes
(11 hand-picked plus 45 random station zips, including 02290
Hohenpeißenberg from 1781) found these classes:

| class | Datenquelle text (abridged) | terms | kept? |
|---|---|---|---|
| BAK | "Klimaroutine des DWD (3 Termine: um 07, 14, 21 MOZ, ab 01.01.1987 07:30,14:30,21:30 MEZ) … nach Beobachteranleitung für Klimastationen (BAK)" | 07/14/21 | yes |
| SYNOP-derived | "Klimaroutine nach 1.4.2001, generiert aus SYNOP-Meldungen (3 Termine 06, 12, 18 UTC …)" | 06/12/18 UTC | yes |
| eMD | "Klimaroutine des eMD 1949-1966 …" / "eMD 1967-1990 … synoptische Haupttermine (00,06,12,18 UTC)" | 07/14/21, then 4 terms | no |
| KLIDADIGI | "Klimadaten nacherfasst (3 Termine: 07,14,21 / 06,14,22 / 08,14,20 MOZ)" | mixed | no |
| Säkularstation | "Klimadaten der Säkularstation Potsdam und Hohenpeißenberg (ca 07, 14, 21 MOZ)" | 07/14/21 | no |

Findings:

- **Old scales before ~1905.** Whole station-years have *only even*
  Beaufort numbers (0/2/4/6/8). This looks like a coarser historical scale
  mapped onto Beaufort. Cases: 00003 Aachen 1891–1894, 01425 1893–1902,
  00402 1880–1882, and Hohenpeißenberg's Säkularstation period in the
  1860s–1870s (only 0/1/2/4/6). Across the BAK rows of the random sample,
  the odd-number share is 0.33–0.42 per decade before 1900 and 0.50–0.54
  from 1910 on. One start year, **1936-01-01**, is therefore pinned for all
  stations. It is a conservative margin after the last even-only year seen
  (1902). 1936-01-01 is also the first day of 44 station files (01975,
  02014, 05371, …). The cut touches only the 104 of 1147 files that begin
  before 1936; 999 files begin later. The build counts any station-year from
  1936 on that is still even-only (≥ 300 values) in
  `ingest_stats.json` → `even_only_station_years`; the probe set has zero.
- **BAK → SYNOP-derived switch (2001-04-01).** Per-station comparison of
  BAK 1991–2000 with SYNOP-derived 2002–2011 at the 24 probe stations that
  span the switch: the mean Beaufort number stays within ±0.3 at 19 of them.
  For example, Hamburg-Fuhlsbüttel 2.66→2.85, Potsdam 2.87→2.86, Bremen
  2.94→2.90 and Aachen 2.26→2.31. A few stations shift more (01103
  1.33→2.52, 04300 1.52→1.93), which looks like ordinary station or
  instrument changes. The visible systematic effect is fewer reported calms:
  p(0) drops at 22 of the 24 stations, with the per-station median falling
  from 4.0% to 1.2%, because
  SYNOP-derived values come from the reported (mostly anemometer) wind
  speed. Both classes carry the same integer Bft lattice at three terms per
  day, so both are kept, as in the accepted
  `dwd_cdc_subdaily_state_of_ground_code_u8`. This change is documented,
  not hidden. In BAK periods the force itself may also have been estimated
  from Beaufort effects or read from an anemometer; the metadata does not
  say which per station.
- **QN_4** (quality level) is not filtered. In the probes the kept BAK rows
  are QN 5 (58%), QN 10 (41%) and QN 1 (0.2%). The SYNOP-derived rows are
  QN 10 (66%), QN 9 (29%), QN 3 (4.5%) and QN 1 (0.8%). The value
  distributions per QN are alike (BAK QN 5 mean 2.30, QN 10 2.00; SYNOP
  QN 9 2.63, QN 10 2.52). No QN encodes a different reduction method; it is
  the level of quality control applied. The build reports the realized
  QN × class counts.

One rule is therefore applied to every station (`scripts/fk.py`):

1. keep rows with `MESS_DATUM >= 1936010100`;
2. the row's date must fall in exactly one FK_TER period whose Datenquelle
   is **BAK** or **SYNOP-derived**; everything else is dropped and counted;
3. BAK rows must be at hour 07/14/21 and SYNOP rows at 06/12/18. Off-term
   rows are dropped and counted (e.g. one stray hour-00 row per station at
   the 2001 switch);
4. `FK_TER = -999` rows are **dropped** and counted per station
   (`rows_missing_dropped`); kept rows stay in file (time) order and are
   written unchanged as uint8;
5. a station is kept with ≥ 1000 kept values and ≥ 3 distinct values.
   One station zip makes one sample; stations are never concatenated or
   merged (the historical archive has exactly one zip per station, and
   `recent/` is not used).

Every product row in every zip must parse, belong to the zip's station, have
a strictly increasing MESS_DATUM and carry FK_TER in 0..12 or -999. Anything
else stops the build; nothing is clamped.

## Realized output

Build of 2026-12-24 over all 1147 zips:

- **1045 samples, 35,930,901 values = bytes** (uint8), one per station;
  values per sample min / median / max = 1005 / 28,471 / 98,605.
- 102 stations excluded, all as thin (< 1000 kept values; 93 of them have
  zero kept rows because their whole record is eMD, KLIDADIGI or
  pre-1936). None fails the ≥ 3 distinct values rule.
- Rows: 47,573,188 total. Kept: 27,905,377 BAK + 8,028,940 SYNOP-derived.
  Dropped: 3,667,757 before 1936, 3,723,311 eMD, 3,532,376 KLIDADIGI,
  92,041 Säkularstation, 461,566 outside any documented FK_TER period,
  586 SYNOP off-term, and 161,234 missing (-999). The 3,416 values in
  excluded stations are also not written.
- Stations with BAK rows: 932; with SYNOP-derived rows: 546.
- QN_4 of the kept rows: BAK QN 5 15.48 M, QN 10 12.18 M, QN 1 0.24 M,
  QN 3 3.5 k; SYNOP QN 10 4.02 M, QN 9 2.77 M, QN 3 1.04 M, QN 1 0.19 M.
- Value histogram: 0: 3.45 M, 1: 10.07 M, 2: 10.14 M, 3: 7.05 M,
  4: 3.26 M, 5: 1.29 M, 6: 459 k, 7: 140 k, 8: 47.7 k, 9: 11.0 k,
  10: 3019, 11: 587, 12: 219. The top value has a 28.2% share of the
  family. The largest per-station top share is 84% (19580, mostly Bft 1:
  sheltered stations report light air most of the time); 30 stations are
  above 60%.
- Even-only station-years from 1936 on: one (05498, 1980, 1098 values of
  only 2/4/6). Station 05498 is 97–99% even in 1978–1982 too, which looks
  like one observer's habit. A scan of all station-years from 1936 on
  (every period class, ≥ 300 values) finds 8 of 39,459 that are > 95% even,
  so this is one station's quirk and not a scale regime. The values are
  kept as published.
- Bft 10–12 occur 3825 times in total (e.g. station 00001 Aach has
  max 12). They are published FK_TER values in 0..12 and are kept
  unchanged.

## Strict v2

**Full build (1045 stations, 2026-12-24): verdict OK**, no redundant series,
no sibling clones, no fill or interleave warnings. Best ratio 3.40 (top op
`zl.sparse_num`), production geomean 3.56 (gap +0.5%), mode share 0.341.
Nearest neighbours (fdist / d_bf / c_top3):

| family | fdist | d_bf | c_top3 |
|---|---|---|---|
| ATLAS silicon hit counts `pixel_hits_u8` / `pix` | 0.132 / 0.133 | 0.18 | 0.19 |
| ATLAS silicon hit counts `sct` / `sct_hits_u8` | 0.166 / 0.168 | 0.038 | 0.052 |
| `tr_ood:total_cloud_cover_okta_u8` | 0.207 | 0.095 | 0.170 |
| ATLAS `gn2_track_origin_i8` | 0.227 | 0.066 | 0.066 |
| `dwd_cdc_hourly_total_cloud_cover_okta_u8` | 0.245 | 0.102 | 0.162 |

The ATLAS SCT hit count is the closest call. It matches on compression
(d_bf below 0.05) but is outside the fdist (< 0.15) and c_top3 thresholds,
so all four clone conditions never hold together. The physical quantity is
unrelated (particle-track detector hit counts).
`dwd_cdc_subdaily_state_of_ground_code_u8` and
`noaa_asos_1min_pg1_wind_speed_u8` are not among the 10 nearest families.

### Probe run (author phase)

`tools/autocollect/strict_v2.py gate` on the 51 probe stations gave verdict
**OK** (not redundant). Best bruteforce ratio 3.61 (top op `zl.sparse_num`),
production gap −1.02%, mode share 0.50. The nearest family is the ATLAS
pixel hit counts (`cern_opendata_atlas_jetset_track_silicon_hit_counts_u8:pix`)
at fdist 0.091, but it is not a clone (d_bf 0.122, c_top3 0.157). The next
is the Hyperliquid order count at fdist 0.226. The DWD okta family
(`tr_ood:total_cloud_cover_okta_u8`) is at fdist 0.277 (d_bf 0.154).
Neither `dwd_cdc_subdaily_state_of_ground_code_u8` nor
`noaa_asos_1min_pg1_wind_speed_u8` is among the 10 nearest families, all of
which are within fdist 0.30.

## Scripts

- `download.sh` fetches the terms (CC BY 4.0 text required), the station
  list and the listing. `scripts/discover.py` re-derives the zip list from
  the listing and compares it to `scripts/pinned_files.tsv`; drift stops the
  script unless `ALLOW_LISTING_DRIFT=1`. Zips are fetched resumably
  (`curl -C -`, stall-based speed limit) with an exact size check. Each zip
  is then validated (CRCs, product and parameter members, header, FK_TER
  unit Bft, station id and FK alphabet of every row) and inventoried by
  sha256 in `downloads/<id>/download_inventory.tsv`.
- `build.sh` writes `samples/<id>/wind_force_fk_ter_bft_u8/station_<id>.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`. The stats
  hold the row totals, the QN_4 × class counts, every Datenquelle text per
  class and the even-only station-years.
- `verify.sh` runs an independent csv-module re-derivation of every sample.
  It checks bytes, sha256, index sizes, min/max and distinct counts, and the
  manifest totals. It rejects values above 12, degenerate stations, fewer
  than 10 distinct Beaufort numbers across the family, and any value filling
  ≥ 80% of the family.

## Relation to other recipes

This recipe shares the DWD CDC portal with the accepted
`dwd_cdc_subdaily_state_of_ground_code_u8`,
`dwd_cdc_hourly_total_cloud_cover_okta_u8`,
`dwd_cdc_hourly_present_weather_ww_code_u8`,
`dwd_cdc_hourly_cloud_layer1_genus_code_u8`,
`dwd_cdc_hourly_sunshine_duration_u8` and others. It differs from all of
them in product directory (`subdaily/wind`), files and quantity: an ordinal
wind-force class. The nearest quantity elsewhere is
`noaa_asos_1min_pg1_wind_speed_u8`, an anemometer speed in knots at 1-minute
cadence: a different scale, generation process and cardinality. No download
is shared.
