# dwd_cdc_hourly_cloud_layer1_genus_code_u8

DWD Climate Data Center hourly **cloud genus of the lowest reported layer**
(`V_S1_CS`, WMO genus 0 Ci, 1 Cc, 2 Cs, 3 Ac, 4 As, 5 Ns, 6 Sc, 7 St, 8 Cu,
9 Cb) as reported by **human synoptic observers** at German stations. Source:
the quality-controlled `historical/` annual version of the hourly
`cloud_type` product. One uint8 sample per station, restricted by a single
rule to the station's contiguous hourly observer era from 1991 on.

- Source: <https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/hourly/cloud_type/historical/>
  (595 zips, 1,236,588,474 bytes, all dated 10-Jun-2026, data to 2025-12-31;
  247 zips, 1,206,976,459 bytes planned; listing of 2026-12-20 pinned in
  `scripts/pinned_files.tsv`)
- License: CC BY 4.0 (`Terms_of_use.txt`, Status May 2024, and the COPYRIGHT
  section of the dataset description PDF v24.03). Attribute Deutscher
  Wetterdienst.
- Field definition: description PDF ("V_S1_CS: cloud type of 1. layer,
  missing value = -999"; "V_N_I: P = by human person, I = by instrument") and
  the per-station parameter metadata in every zip ("V_S1_CS; Wolkengattung in
  der ersten Schicht; Code; Daten aus SYNOP-Meldungen (FM 12 ...)").

## Codes and missing-value policy

| source V_S1_CS | stored | meaning |
|---|---|---|
| 0..9 | 0..9 | genus Ci, Cc, Cs, Ac, As, Ns, Sc, St, Cu, Cb |
| -1 | 254 | genus not determinable (SYNOP `/`; nearly always with V_N = -1, sky obscured) |
| -999 | 255 | no layer genus reported (mostly clear sky V_N = 0; also cloudy hours without a genus, some obscured hours) |

Rows whose **total cover is missing (V_N = -999)** are dropped and counted
(`rows_vn_missing_dropped` in the index): the observation itself is
incomplete. They are rare (5-60 rows per station run in the probes). The
-1/-999 sentinels are otherwise kept as reserved codes so each sample stays
the native hourly timeline. Missing hours are not inserted.

## Why this selection (homogeneity)

Author-phase probes of 9 zips (00044, 00222, 00433 Berlin-Tempelhof,
00954, 01048 Dresden-Klotzsche, 01185, 02290 Hohenpeißenberg, 02503,
03987 Potsdam) showed:

- 1981-1989 the column is entirely -999 at every probed station. Genus
  reporting (SYNOP FM 12) starts in mid-1990 in the former West (1990 has
  only ~40-45% of rows reported) and late 1991 in the former East (1991 ~14%);
  from then on 84-95% of rows carry a genus or -1.
- A few stations also hold an older FM 11 genus era (00433: hourly
  1955-1970, ~87-92% reported; 02290: 3-hourly-or-sparser 1949-1978). That is
  a different code form and period and is excluded by a fixed 1991 cut.
- The era ends with automation, at a station-specific date (00433 2008,
  02290 ~2015, 03987 2020, 01048 2022): instrument total cover appears
  (V_N_I = 'I') and the genus becomes -999 (share of reported rows falls to
  0-62%). Hohenpeißenberg shows a partially automated phase 2015-2018 with
  instrument cover in 4-18% of hours.
- Zips below ~250 kB hold only 3-hourly/daytime records (at most ~1,750
  rows per year) in this era.

One rule is therefore applied to every station (`scripts/cs.py`):

- a station-year qualifies when its **calendar year is ≥ 1991**, it has
  **≥ 8000 product rows** (hourly cadence), **≥ 75% of rows with
  V_S1_CS ≠ -999** (genus actually being reported) and **≥ 98% of rows with
  V_N_I = 'P'** (human observer);
- per station the **longest run of consecutive qualifying years** (earliest
  on ties) is kept and must span **≥ 2 years**, so a sample is one contiguous
  timeline (no splicing across gaps);
- a station is kept with ≥ 6 distinct genus codes and no value at ≥ 80%.

Probe results with this rule: 00433 1991-2007 (148,789 values), 01048
1992-2021 (262,822), 02290 1991-2012 (192,323; 2013 has 71% reported),
03987 1992-2019 (245,302); 00044 has a single hourly year (1994) and is
excluded. Per-station shares: 255 ≈ 9-11%, 254 ≈ 0.1-11% (high at the
foggy mountain station 02290), Sc/Cu ≈ 23-27% each.

`MESS_DATUM` must be strictly increasing (duplicates stop the build).
`QN_8` is ignored (quality level, not a selector). `V_S1_CSA` (the genus
abbreviation) is cross-checked against `V_S1_CS`; mismatches are counted
(zero in the probes).

## Scope note (only layer 1)

Only `V_S1_CS` is emitted. Layers 2-4 are statistically similar siblings of
the same quantity (and mostly -999), layer heights (`V_S1_HHS`, metres) are a
different quantity, and layer amounts (`V_S1_NS`, oktas) are a sibling of the
accepted `dwd_cdc_hourly_total_cloud_cover_okta_u8`.

## Realized output

Build of 2026-12-20 (`filtered/<id>/ingest_stats.json`):

- 247 planned stations scanned, **123 kept**, 124 excluded: 121 have no
  qualifying year and 3 have a single one, so their run is shorter than
  2 years (26,051 values, not emitted).
- **17,892,754 values = 17,892,754 bytes**, 2,053 station-years. Values per
  sample: min 16,493, median 148,661, max 285,192. Run length: 2-33 years,
  median 17.
- Station coverage by year: 36 stations in 1991, a peak of 105 in 1999,
  83 in 2007, 48 in 2012, 25 in 2019 and 3 in 2025 (these follow the
  automation dates).
- Row accounting, out of 68,042,796 product rows:
  - 16,320,471 before 1991
  - 32,810,431 in non-qualifying years
  - 991,832 in qualifying years outside the longest run
  - 1,257 with V_N = -999 dropped inside runs (at most 60 per station)
  - V_S1_CSA mismatches: 0
- Value histogram:

  | code | values |
  |---|---|
  | 0 Ci | 1,539,930 |
  | 1 Cc | 5,307 |
  | 2 Cs | 133,808 |
  | 3 Ac | 1,635,788 |
  | 4 As | 172,594 |
  | 5 Ns | 25,300 |
  | 6 Sc | 4,477,505 |
  | 7 St | 2,779,558 |
  | 8 Cu | 4,956,809 |
  | 9 Cb | 181,451 |
  | 254 | 225,423 |
  | 255 | 1,759,281 |

  The most frequent code overall is Cu at 27.7%.
- Per station:
  - 118 of the 123 stations use all 10 genus codes.
  - The highest top-value share is 42.0% (Freiburg).
  - The highest 255 share is 21.1% (Nürburg).
  - The highest 254 share is 37.5% (Feldberg/Schwarzwald), then 35.1%
    (Wasserkuppe). Both are fog-bound summit stations, where the sky is often
    obscured.

## Scripts

- `download.sh`: terms (CC BY 4.0 text required), description PDF (hash
  warns on change), station list and listing. `scripts/discover.py`
  re-derives the planned zip list from the listing and compares it to
  `scripts/pinned_files.tsv`; drift stops the script unless
  `ALLOW_LISTING_DRIFT=1`. Zips are fetched resumably (`curl -C -`,
  stall-based speed limit) with an exact size check, then validated (CRCs,
  product and parameter members, 22-column product header, station id,
  V_S1_CS alphabet) and inventoried by sha256.
- `build.sh`: writes `samples/<id>/cloud_layer1_genus_code_u8/station_<id>.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: an independent csv-module re-derivation of every sample
  (header-name column lookup, integer-ratio thresholds, its own run finder).
  It checks the bytes, sha256, the V_N = -999 drop counts, index sizes,
  min/max, the alphabet {0..9, 254, 255} and the manifest totals, and rejects
  degenerate output.

## Relation to other recipes

Same portal as the accepted `dwd_cdc_hourly_total_cloud_cover_okta_u8`
(`hourly/cloudiness`, V_N oktas 0..8), `dwd_cdc_hourly_present_weather_ww_code_u8`
(`hourly/weather_phenomena`, WW 0..99) and `dwd_cdc_hourly_sunshine_duration_u8`,
but a different product directory, different files and a different quantity:
a 10-genus categorical code plus two reserved states, with weather-regime
persistence. The nearest cross-portal family is
`nrel_nsrdb_goes_v322_cloud_type_codes_i8` (satellite retrieval classes on a
grid, a different generation process). Nothing is reused from those recipes'
downloads.
