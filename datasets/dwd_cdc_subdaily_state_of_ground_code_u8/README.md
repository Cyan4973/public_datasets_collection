# dwd_cdc_subdaily_state_of_ground_code_u8

DWD Climate Data Center **state of the ground** (`EK_TER`, Erdbodenzustand),
observer-coded three times a day at German climate stations. Source: the
quality-controlled `historical/` annual version of the sub-daily `soil`
product. One uint8 sample per station. A single rule restricts the samples to
the code table in force since 1986 and to the DWD three-term climate lattice.

- Source: <https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/subdaily/soil/historical/>
  (1029 zips, 102,035,464 bytes, all dated 11-Jun-2026; the listing of
  2026-12-20 is pinned in `scripts/pinned_files.tsv`). `recent/` (30 small
  rolling zips that overlap historical/) is not used.
- License: CC BY 4.0 (`Terms_of_use.txt`, Status May 2024: "The Creative
  Commons BY 4.0 - Licence "CC BY 4.0" apply."). Attribute Deutscher
  Wetterdienst.
- Code table: DWD `CODE_KL` (Referat KU 21, "Kennungen natürlicher
  Zustände", last changed 01.11.2007), section "EK - Erdbodenzustand in
  Klimameldungen", fetched from `subdaily/standard_format/code_kl.pdf`. This
  is DWD's own table, not WMO 0901.

## Codes (CODE_KL, valid from 1986-01-01)

| code | meaning |
|---|---|
| 0 | trocken (dry) |
| 1 | feucht (moist) |
| 2 | nass, Pfützenbildung (wet, puddles) |
| 3 | überflutet (flooded) |
| 4 | gefroren, hart, trocken (frozen, hard, dry) |
| 5 | Glatteis / Eisglätte (glaze, icy) |
| 6 | ≥ 50% of the ground covered by solid precipitation other than snow (graupel, hail) |
| 7 | ≥ 10% of the ground (patches or more) covered by compact or wet snow |
| 8 | ≥ 10% of the ground (patches or more) covered by loose, dry snow |
| 9 | closed snow cover with drifts ≥ 50 cm |

CODE_KL also states "bis zum 31.12.1985 galt die folgende Kodierung", a
**different** 0..9 table: 2 = wet/flooded/puddles, 3 = frozen hard dry,
4 = partly covered by snow/graupel/hail, 6 = melting snow cover, 7/8 = snow
< 15 cm on unfrozen/frozen ground, 9 = snow ≥ 15 cm. The same digit therefore
means different things before and after 1986.

## Why this selection (homogeneity)

Author-phase probes of 10 zips (00001 Aach, 00003 Aachen, 00691 Bremen, 01684
Görlitz, 01975 Hamburg-Fuhlsbüttel, 02014 Hannover, 03987 Potsdam, 04154
Remscheid-Lennep, 05100 Trier-Petrisberg, 05371 Wasserkuppe) showed:

- **Code-table break at 1986-01-01** (western stations). Code 3 occurs on
  roughly 10-100 terms per year up to 1985 (old meaning: frozen) and on 0-5 per year
  from 1986 on (new meaning: flooded). Code 6 drops the same way. Former East
  German stations (eMD) show the same drop already in 1981.
- **eMD lattice**: from 1981 to 1990, the eMD periods hold 4 terms per day at
  00/06/12/18 UTC (1460-1464 rows/year, Görlitz and Potsdam). The parameter
  metadata labels them "Klimaroutine des eMD 1967-1990 ... synoptische
  Haupttermine (00,06,12,18 UTC)".
- **Term-time change in 1987**: the metadata of the DWD Klimaroutine period
  reads "3 Termine: um 07, 14, 21 MOZ, ab 01.01.1987 07:30,14:30,21:30 MEZ ...
  nach Beobachteranleitung für Klimastationen (BAK)". In the data the terms
  stay labelled 07/14/21 (3 rows per day).
- **2001-04-01 switch to SYNOP-derived values**: the metadata reads
  "Klimaroutine nach 1.4.2001, generiert aus SYNOP-Meldungen (3 Termine 06,
  12, 18 UTC ...)". The data move to hours 06/12/18 on that day (2001 contains
  both sets). The code alphabet and distribution stay consistent across this
  break at every probed station spanning it (8 stations, not just Aachen),
  e.g. for 1987-2001-03 vs 2001-04 on:
  Aachen 0: 0.153/0.147, 1: 0.752/0.743, 7: 0.027/0.046;
  Hannover 0: 0.218/0.204, 1: 0.605/0.643, 2: 0.070/0.058;
  Potsdam 0: 0.336/0.300, 1: 0.475/0.516, 7: 0.077/0.076;
  Wasserkuppe (950 m) 7: 0.183/0.183, 8: 0.093/0.077, 9: 0.033/0.038.
  Codes 3 and 6 are near zero in both periods.

One rule is therefore applied to every station (`scripts/ek.py`):

1. keep rows with `MESS_DATUM >= 1986010100` (current code table only; older
   rows are dropped, never re-coded);
2. the row's date must fall in exactly one EK_TER period of the station's
   `Metadaten_Parameter_ek_termin_<id>.txt` whose Datenquelle is the **BAK**
   Klimaroutine or the **SYNOP-derived** Klimaroutine after 2001-04-01. eMD
   periods, other documented processes (e.g. KLIDADIGI re-digitised data,
   which is pre-1945 in the probes), undocumented dates and ambiguous
   overlaps are dropped and counted;
3. BAK rows must be at hour 07/14/21 and SYNOP rows at 06/12/18. Off-term rows
   are dropped and counted;
4. kept rows stay in file (time) order; EK_TER 0..9 is written unchanged,
   `-999` becomes **255 in place** and is counted per station
   (`missing_255_count`);
5. a station is kept with ≥ 1000 valid values, ≥ 3 distinct codes and ≤ 50%
   missing. Stations are never concatenated or merged.

Every product row in every zip must parse, belong to the zip's station, have
a strictly increasing MESS_DATUM and carry EK_TER in 0..9 or -999. Anything
else stops the build; nothing is clamped. `QN_4` (the quality level) is
ignored.

## Realized output (build of 2026-12-20)

- 1029 station zips scanned, **771 stations kept** (258 excluded: 252 with
  < 1000 valid values from 1986 on, most of them with none; 6 with > 50%
  missing). Exclusions are listed in `filtered/<id>/ingest_stats.json`.
- **14,381,720 values = 14,381,720 bytes** (uint8), 376,720 of them missing
  (255, 2.6%). Values per station: min 1008, median 19,431, max 43,783.
- Rows: 36,049,182 read. 20,997,541 dropped as pre-1986, 228,864 eMD,
  250,650 in undocumented periods, 37,435 in other periods (14 periods with
  KLIDADIGI re-keyed or Saekularstation Datenquelle texts), 163 off-term
  SYNOP rows. 10,014,202 BAK rows and 4,520,327 SYNOP-derived rows kept,
  152,809 of them in excluded stations. 659 kept stations have BAK rows,
  456 have SYNOP-derived rows.
- Histogram: 1 53.6%, 0 24.0%, 7 6.8%, 2 4.5%, 4 4.2%, 8 3.6%, 9 0.56%,
  5 0.12%, 3 0.017%, 6 0.012%, 255 2.6%. The top valid code fills 55% of
  valid values overall and at most 85% at any single station.

## Scripts

- `download.sh` fetches the terms (CC BY 4.0 text required), `code_kl.pdf`
  (PDF magic required; a hash change only warns), the station list and the
  listing. `scripts/discover.py` re-derives the zip list from the listing and
  compares it to `scripts/pinned_files.tsv`; drift stops the script unless
  `ALLOW_LISTING_DRIFT=1`. Zips are fetched resumably (`curl -C -`, stall-based
  speed limit) with an exact size check. Each zip is then validated (CRCs,
  product and parameter members, header, station id and EK alphabet of every
  row) and inventoried by sha256.
- `build.sh` writes `samples/<id>/state_of_ground_ek_code_u8/station_<id>.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`. The stats
  list the Datenquelle texts that were left unclassified.
- `verify.sh` runs an independent csv-module re-derivation of every sample. It
  checks bytes, sha256, index sizes, min/max and missing counts, and the
  manifest totals. It rejects constant or degenerate output, values other than
  0..9 or 255, and any code filling ≥ 80% of the valid values.

## Relation to other recipes

This recipe shares the DWD CDC portal with the accepted
`dwd_cdc_hourly_total_cloud_cover_okta_u8`,
`dwd_cdc_hourly_present_weather_ww_code_u8`,
`dwd_cdc_hourly_cloud_layer1_genus_code_u8`,
`dwd_cdc_hourly_sunshine_duration_u8`,
`dwd_cdc_woodland_fire_danger_wbi_level_u8` and
`dwd_cdc_grids_germany_daily_frost_depth_cm_u8`. It differs from all of them
in product directory (`subdaily/soil`), files and quantity: the observed
surface state of the ground, at three terms per day. No download is shared.

Strict v2 (`tools/autocollect/strict_v2.py gate`) on the full 771-sample build gave
verdict OK. Best bruteforce ratio 7.996 (top op `zl.delta_int`), production
gap -1.02%, mode share 0.746. The nearest family is
`opendata_bcn_trams_traffic_state_u8` at fdist 0.183 (d_bf 0.197, not a
clone). The next nearest are Seattle parking occupancy u8 (0.206) and
covertype col 55 (0.240). None of the 10 nearest neighbours (fdist ≤ 0.275)
is a DWD recipe. The author-phase probe on 8 samples had already put the DWD
siblings at fdist 0.67-1.38.
