# ICES DATRAS CA otolith age (AgeRings) int8 development

## Outcome

Accepted `ices_datras_ca_otolith_age_rings_i8`. It holds the otolith-read ages of individually sampled fish, in whole years (DATRAS CA field `AgeRings`), from the ICES-coordinated otter-trawl bottom-trawl surveys.

This family is distinct from the accepted `ices_datras_hl_catch_category_weight_g_u32`. That recipe downloads the HL (catch/length-frequency) and HH (haul) record types, and its quantity is per-haul catch weight in grams. This recipe downloads only the CA (biological sample) record type, which is a separate published file per survey-year-quarter, and its quantity is fish age. No source file or column is shared. No age or otolith measurement exists in the local or downstream corpus at any width.

## Source and rights

- Source: ICES DATRAS, `https://datras.ices.dk/Data_products/Download/GetDATRAS.aspx?recordtype=CA&survey=..&year=..&quarter=..`. These are anonymous GETs. The survey/year/quarter triples come from the DATRAS XML web services (`getSurveyList`, `getSurveyYearList`, `getSurveyYearQuarterList`) via `discover.sh`.
- Pinned scope: 573 triples in `resources.tsv`, resolved 2026-12-21.
- Download: 427 zips (23,152,983 bytes, 3,467,839 CA rows) and 146 HTTP 204 empty quarters (mostly early years without CA data); no failures.
- Byte identity: not pinned, because the server rebuilds each zip per request and DATRAS is periodically reprocessed. Per-zip size, sha256, row count and max `DateofCalculation` are recorded in `inventory.tsv`, as for the accepted HL recipe.
- License: CC BY 4.0. The ICES Data Policy (approved by ICES Council, October 2021) states "All public data are under the Creative Commons (CC BY 4.0) licence". DATRAS is not among the excluded categories (RDBES commercial catch, VMS/logbook, NGO biodiversity data, VME locations). The DATRAS portal page states that raw data "can be freely downloaded according to the ICES Data policy" and links "CC BY 4.0 (for open access data)".
- Field semantics: the ICES DATRAS field description workbook defines the field as "Age of specimen in years" and adds: "For the fields with no information but header, please submit -9".

## Shape and conversion

Each natural record is one published DATRAS CA file: one survey × year × quarter, all national vessels. Each CA row is one biological sample record, usually one fish and sometimes an age-length group. Each row contributes its `AgeRings` value once, in published row order (haul, then species, then length class). Values are not expanded by `CANoAtLngt`.

- `-9`, the documented DATRAS missing code (fish measured but not aged), is kept as the native value. This is why the stream is signed int8.
- 2,324 negative values other than -9 are neither ages nor a documented code. They are dropped and counted, never remapped:
  - 2,322 are Spanish hake coded `-1`, in SP-NORTH 2021/2022/2025 Q4 and SP-PORC 2021 Q3;
  - the other two are Polish `-5` and `-95` in BITS 2023 Q1.
- No blank or NA cells exist. Non-integral values and values above 127 are fatal.
- In-range published values are not edited. 54 values of `99` (all Danish *Platichthys flesus*, BITS 2007–2012; the manifest and README say "cod", which is wrong) and one `53` (Danish *Pleuronectes platessa*, BITS 2012 Q1) are kept as published. They are probably national "unreadable" codes and make up 0.002% of values.
- Per-file rule, applied uniformly: 63 quarters with fewer than 1,000 values and 32 quarters with a `-9` share of 80% or more are dropped. All 95 are listed in `ingest_stats.json`.
- Scope rule: the 13 IBTS surveys (NS-IBTS, EVHOE, FR-CGFS, IE-IGFS, NIGFS, PT-IBTS, ROCKALL, SCOROC, SCOWCGFS, SP-ARSA, SP-NORTH, SP-PORC, SWC-IBTS) plus BITS, years up to 2025. Beam-trawl surveys, DWS (ages above 100), Test-DATRAS and special-purpose surveys are excluded.

## Accepted output

- Primary samples: 332 (BITS 65, NS-IBTS 66, NIGFS 31, SP-NORTH 30, SCOWCGFS 29, IE-IGFS 23, SP-PORC 21, SWC-IBTS 19, EVHOE 17, SCOROC 11, FR-CGFS 8, ROCKALL 6, PT-IBTS 4, SP-ARSA 2)
- Primary values and bytes: 3,277,331 (int8)
- Sample size: minimum 1,002, median 5,158.5, maximum 63,357 values
- `-9` share: 0.260 for the series, 0.787 in the worst sample
- Stored values: `-9` 852,232; 0: 179,803; 1: 567,855; 2: 571,953; 3: 418,196; 4: 272,724; 5: 167,980, then a geometric tail to 31; also `53` ×1 and `99` ×54
- Strict v2: OK. Best ratio 3.69 (`zl.delta_int`), gap -2.34%. Nearest family `dwd_cdc_hourly_cloud_layer1_genus_code_u8` at fdist 0.348 (d_bf 0.31, not a clone). No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `python3 tools/autocollect/gate.py staging/ices_datras_ca_otolith_age_rings_i8`: PASS, no warnings.
- `bash staging/.../verify.sh`: `verify_ok samples=332 values=3277331 bytes=3277331`. `build.sh` and `verify.sh` make no network calls.
- Independent byte check: my own `csv.DictReader` parse with drop-negatives-except-−9 matches the stored int8 bytes exactly for SP-NORTH 2021 Q4 (562 hake −1 dropped), SP-PORC 2021 Q3 (540 dropped), BITS 2023 Q1 (the −5 and −95 dropped), BITS 2008 Q1, BITS 2010 Q4, IE-IGFS 2018 Q4 and NIGFS 2015 Q1.
- Raw CSV inspection (NS-IBTS 2020 Q1, BITS 1995 Q1, NS-IBTS 1985 Q1) confirmed real CA records: a 36-column header, stepped age runs per species and length class, `CANoAtLngt` mostly 1, and age-length-key style rows in the old years.
- Per-sample statistics: 9–26 distinct values, entropy 1.3–3.4 bits, mode share median 0.32 and max 0.787, no duplicate sha256.
- Near-duplicate scan: no 96-value window with at least 6 distinct values occurs in more than one sample. The renamed survey series do not overlap in years.
- Full scan for values above 35: only the 99s (DK flounder) and the 53 (DK plaice).
- Rights: I fetched the ICES Data Policy and DATRAS portal pages myself and confirmed the quotes above. A grep for credentials in the scripts found nothing.
- Novelty: `novelty.py --terms` and `--type/--instrument/--archive` match only the HL recipe, at the archive level. The `--url` mode crashed on a malformed URL in another recipe, so I grepped manifests directly: `datras` occurs only in the HL and CA recipes, and the HL recipe uses `recordtype=HL`/`HH`.
