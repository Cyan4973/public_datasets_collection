# DWD CDC sub-daily state-of-ground code uint8 development

## Outcome

Accepted `dwd_cdc_subdaily_state_of_ground_code_u8`, built from the quality-controlled `historical/` annual version of DWD CDC's sub-daily `soil` product (all zips dated 2026-06-11).

Each sample is one German climate station's observer-coded **state of the ground** (`EK_TER`, Erdbodenzustand). The codes come from the DWD `CODE_KL` table valid from 1986-01-01:

| code | meaning |
|---|---|
| 0 | dry |
| 1 | moist |
| 2 | wet, with puddles |
| 3 | flooded |
| 4 | frozen, hard and dry |
| 5 | glaze |
| 6 | at least 50% graupel or hail |
| 7 | at least 10% compact or wet snow |
| 8 | at least 10% loose dry snow |
| 9 | closed snow cover with drifts of at least 50 cm |

The values are taken at three climate terms per day and kept in native time order.

This is a new quantity on a well-used portal. Six accepted DWD CDC 8-bit siblings read other product directories:
- hourly cloudiness (oktas);
- hourly weather_phenomena (ww);
- hourly sun;
- hourly cloud_type (genus);
- the WBI fire-danger index;
- the frost-depth grids.

None of them uses `subdaily/soil` or this quantity, and nothing comparable exists downstream.

## Source and rights

- Source: <https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/subdaily/soil/historical/>
- Listing of 2026-12-20: 1,029 `terminwerte_EK_*_hist.zip`, 102,035,464 B. All of them are pinned by name and exact size in `scripts/pinned_files.tsv` and downloaded. `recent/` is not used.
- Validation: `download.sh` checks every zip's CRCs, the product and parameter-metadata members, the product header, the station id of every row and the EK_TER alphabet (0..9 or -999). It then writes a sha256 inventory.
- Code table: DWD `code_kl.pdf` ("CODE_KL, Kennungen natürlicher Zustände", last changed 01.11.2007), sha256 `4ea56dae5016b2addc782000e06a144a5a8a6351aa63568f970432bb6ae545f6`. The section "EK - Erdbodenzustand in Klimameldungen" gives the current table and states "bis zum 31.12.1985 galt die folgende Kodierung", a different 0..9 table.
- License: CC BY 4.0, stated in CDC `Terms_of_use.txt` (sha256 `85a0a5765c179c025c664603f76a5c27584cd716a4ae332c8147a111ea39ae73`, "Status: May 2024"). Attribute Deutscher Wetterdienst.

## Shape and conversion

- **Natural record:** one station's `produkt_ek_termin_*.txt` (latin-1, `;`-separated: `STATIONS_ID;MESS_DATUM;QN_4;EK_TER;eor`).
- **Selection rule, applied to every station:**
  - keep rows with `MESS_DATUM >= 1986010100` (current code table; older rows are dropped, never re-coded);
  - the row's date must fall in exactly one EK_TER period of `Metadaten_Parameter_ek_termin_<id>.txt` whose Datenquelle is one of:
    - the DWD Klimaroutine following the BAK observer instructions (hours 07/14/21);
    - the post-2001-04-01 Klimaroutine generated from SYNOP reports (hours 06/12/18 UTC).
  - eMD periods (4 terms a day), other documented processes, undocumented dates and off-term rows are dropped and counted.
- **Values:** EK_TER 0..9 is written unchanged as one uint8. `-999` becomes 255 in place. Absent rows are not inserted. Any other value, a wrong station id or a non-increasing timestamp stops the build.
- **Station filter:** at least 1,000 valid values, at least 3 distinct codes and at most 50% missing. Stations are never merged.

## Accepted output

- Stations scanned: 1,029. Kept: **771**. Excluded: 258 (252 with fewer than 1,000 valid values from 1986 on, 6 with more than 50% missing).
- Primary values: **14,381,720** (14,381,720 bytes, uint8), of which 376,720 (2.6%) are 255.
- Values per sample: min 1,008, median 19,431, max 43,783.
- Row accounting, out of 36,049,182 product rows:
  - 20,997,541 before 1986;
  - 228,864 in eMD periods;
  - 250,650 in undocumented periods;
  - 37,435 in other periods (37,252 from Potsdam Säkularstation 03988, a parallel record of kept station 03987; 183 from a 1996 KLIDADIGI slice at Schönwald);
  - 163 off-term SYNOP rows.
- Kept rows: 10,014,202 BAK and 4,520,327 SYNOP-derived; 152,809 of these are in excluded stations. 659 kept stations have BAK rows, 456 have SYNOP-derived rows.
- Histogram:

  | code | values |
  |---|---|
  | 0 | 3,448,935 |
  | 1 | 7,710,196 |
  | 2 | 653,717 |
  | 3 | 2,472 |
  | 4 | 599,740 |
  | 5 | 17,097 |
  | 6 | 1,781 |
  | 7 | 973,225 |
  | 8 | 517,039 |
  | 9 | 80,798 |
  | 255 | 376,720 |

  The top valid share is 55.1% overall and at most 85.4% at any single station.
- Strict v2: **OK**.
  - Own compression: best_bf 7.996 (top op `zl.delta_int`), production gap -1.02%, mode share 0.746.
  - Nearest family: `opendata_bcn_trams_traffic_state_u8`, fdist 0.183, d_bf 0.197 (not a clone).
  - No redundant, sibling-clone, fill or interleave flags.

## Judge checks

- **Gate:** `tools/autocollect/gate.py` passes with no warnings.
- **Verify:** `verify.sh` re-run by the judge (2026-12-20 15:34:45-15:35:21) returned `verify ok: samples=771 values=14381720 median_values=19431`, `excluded={'thin': 252, 'missing': 6}`. The independent csv-module derivation matches every sample byte for byte, along with the index fields and the manifest totals.
- **Local files only:** `build.sh` and `verify.sh` make no network calls and contain no credentials. The name/size columns of `pinned_files.tsv` are identical to `plan.tsv`. The download log reports 1,029 zips and `semantic_validation=ok`.
- **Bytes:** inspected with the standard library.
  - The alphabet is {0..9, 255}, with no duplicate sha256 values or 4 kB heads.
  - Per-sample xz ratio is 0.097-0.150.
  - A naive third re-derivation from raw rows matches exactly for Hannover 02014 (39,810 values, across the 2001-03-31/04-01 switch from 07/14/21 to 06/12/18) and Wasserkuppe 05371 (37,221 values).
  - Seasonality is physical. Snow codes 7-9 at Wasserkuppe (950 m): 0.83 in January, 0.87 in February, 0 from June to September. At Hannover: 0.22 in January.
- **Missing values:** 83% of the 255s sit in 53 stations with more than 10% missing, mostly post-2001 SYNOP-only Bundeswehr airfields at 33-48%. The -999s are present in the source rows (checked for Altenstadt 00125). This is within the documented 50% cap, and Strict v2 raised no fill flag.
- **Homogeneity across 2001:** the judge pooled the 344 stations with both routines. BAK vs SYNOP shares: 0 0.248/0.223, 1 0.541/0.566, 2 0.050/0.048, 4 0.045/0.037, 7 0.070/0.079, 8 0.039/0.035, 9 0.006/0.012. Same alphabet, near-identical distribution.
- **Code table:** the judge opened `code_kl.pdf` and confirmed both the current EK table and the different pre-1986 table. The hash matches the pin.
- **License:** confirmed in the downloaded terms file; the hash matches the pin.
- **Novelty:**
  - `novelty.py --url` crashes with "Invalid IPv6 URL" on another recipe's URL, so the judge ran it through a wrapper in /tmp that tolerates bad URLs.
  - The only same-path matches are the six DWD siblings on other products.
  - `--terms Erdbodenzustand EK_TER "state of ground" terminwerte_EK subdaily/soil` matches nothing in the registry or downstream.
  - `--type/--instrument/--archive` returned 0/0/0.
- **Download ratio:** 102 MB downloaded for 14.4 MB kept, all individual sub-daily observations. This is the whole historical population.
