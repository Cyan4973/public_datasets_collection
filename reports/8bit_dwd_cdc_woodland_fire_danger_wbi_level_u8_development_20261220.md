# DWD CDC woodland fire danger index (WBI) level uint8 development

## Outcome

Accepted `dwd_cdc_woodland_fire_danger_wbi_level_u8`. It holds the daily woodland fire danger level (Waldbrandgefahrenindex, WBI) that the DWD Climate Data Center recomputed for German DWD and partner weather stations with one model/input version (v2-3--0). There is one uint8 sample per station: the station's full historical daily record in date order.

This family is separate from the accepted `dwd_cdc_hourly_total_cloud_cover_okta_u8`, `dwd_cdc_hourly_sunshine_duration_u8` and `dwd_cdc_hourly_present_weather_ww_code_u8`. Those are hourly observations from `observations_germany`. This recipe reads a different subtree (`derived_germany/fire_danger_index`), a different quantity (a modelled daily forest-fire danger class) and different files. The only resource it shares with them is the CDC `Terms_of_use.txt`.

## Source and rights

- Source: <https://opendata.dwd.de/climate_environment/CDC/derived_germany/fire_danger_index/woodland/recomputed/historical/>
- Files: 482 station `csv.gz` files, version v2-3--0, all dated 03-Mar-2026, data up to 2024-12-31; 18,771,489 bytes.
- Every file is pinned by name, exact size and sha256 in `scripts/pinned_files.tsv`.
- Pinned side files: the stations list (sha256 `3d11f849…`), the description PDF v2-3--0, last edited 2026-03-09 (sha256 `916be15f…`), and `Terms_of_use.txt` (sha256 `85a0a576…`).
- Dataset-ID: `urn:wmo:md:de-dwd-cdc:7b048e41-216f-4099-a171-902315742cc8`
- License: CC BY 4.0, stated in two places:
  - `Terms_of_use.txt`: "The Creative Commons BY 4.0 - Licence "CC BY 4.0" apply".
  - The COPYRIGHT section of the dataset's own description PDF: "The Creative Commons BY 4.0 - Licence 'CC BY 4.0' apply."
  - Attribute Deutscher Wetterdienst.

What the value means, according to the PDF:
- There are five danger levels: Level 1 (very low) to Level 5 (very high).
- The daily value is "the highest hourly WBI value during daylight hours".
- The WBI comes from a forest-stand model of microclimate and litter/soil moisture, driven by hourly station weather and mapped to an international five-level scale.
- The model has three regional parameter sets, but they share one output scale.

## Shape and conversion

- **Natural record:** one station file, i.e. one station's complete daily WBI record. Each file becomes one sample.
- **Parsing:** gunzip, latin-1, `;`-separated.
  - The header must be exactly `Stationsindex;Datum;WBI`.
  - The station id must be constant and match the file name.
  - Dates must be strictly increasing.
  - Any violation stops the build.
- **Values:** WBI 1..5 is written unchanged as one uint8 per day.
  - Empty or `-999` values would be dropped and counted. None occur in the 7,797,820 rows.
  - Any other value is fatal.
- **Representation:** `derived_operational_numeric`, a pinned DWD model product published natively as an integer. There is no remap, fill or widening.
- **Exclusions:** stations need at least 1,000 values and at least 2 levels. 4 stations were excluded: 860 (366 days) and 3321, 4748, 19207 (731 days each), 2,559 values in total.
- **Gaps:** 12 kept stations have whole-year gaps in their published record: 13 gaps, 53,330 missing days. Their samples join the published rows in date order, and every join is 31 Dec to 1 Jan. The index records `date_gaps` and `missing_days_in_gaps` for each sample.
- **Not used:** the rolling `recent/` directory (it overlaps the historical files) and the grassland GLFI sibling.

## Accepted output

- Source files validated: 482 (7,797,820 rows, 0 missing values dropped)
- Stations excluded: 4 (2,559 values)
- Primary samples: 478
- Primary values: 7,795,261
- Primary bytes: 7,795,261 (uint8)
- Sample size: minimum 1,461 values, median 16,802, maximum 23,376
- Level histogram (1..5): 5,501,526 / 1,132,291 / 879,856 / 251,444 / 30,144, which is 70.6 % level 1 and 0.39 % level 5
- Highest level-1 share at a single station: 84.0 %
- Aggregate SHA-256 of all samples concatenated in index order: `889174385306193b38f2a452894b5e6e955fa3514a832a565957496620f02a27`
- Strict v2: OK.
  - Best depth-3 ratio 7.86 (`zl.range_pack`); production gap -7.71 %.
  - Nearest family: `bike_weathersit`, with fdist 0.148, d_bf 0.18 and c_top3 0.30, so not a clone.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **gate.py:** PASS, no warnings.
- **verify.sh:** I re-ran it and it passes. Its independent implementation (csv module plus strptime) re-derives every sample byte-exactly and matches the index and manifest totals.
- **Pins:** I re-hashed all 482 local csv.gz files against the pinned sha256 column: all match.
- **Local-only build:** build.sh and verify.sh contain no network calls.
- **Bytes:** I inspected samples with stdlib Python from `/tmp/autocollect/`.
  - Values are exactly 1..5. Day-to-day jumps are mostly 0 or 1.
  - Seasonality is physical: monthly mean level runs from 1.05 in December to 2.19 in July at Görlitz.
  - High or wet sites (Schierke, Garmisch) have the most level-1 days (about 84 %); dry sites (Bad Lauchstädt, Berlin-Marzahn) the fewest (53 to 58 %).
  - No two samples have the same sha256.
- **Cross-station redundancy:** I compared all pairs of the 193 full-length stations.
  - Day agreement runs 0.58 to 0.90, median 0.71.
  - The most similar pair agrees on only 59 % of days where either station is above level 1, and its joint lzma gain is 11 %.
  - So no station is a near-duplicate of another.
- **Gap joins:** I inspected them; all are Dec→Jan with level 1 on both sides, so the join leaves no artefact.
- **Rights:** I read `Terms_of_use.txt` and the COPYRIGHT section of the description PDF myself. Both state CC BY 4.0 for this exact product. The scripts contain no credentials, and the data has no personal fields.
- **Novelty:** the repo `novelty.py` crashes on a malformed IPv6 URL in another manifest. I ran a copy patched only to skip unparsable URLs.
  - The only URL overlap is the CDC terms file.
  - No term matches in the registry or downstream corpus.
  - Type, instrument and archive queries all return 0.
  - Label: `new_quantity`. Low-cardinality ordinal weather-state series already exist in the corpus, so this is not a new modality.
- **Caveat:** this is a low-entropy 5-symbol stream (lzma ratio 0.13 to 0.20). It is accepted because it is the complete natural population, homogeneous, and measurably distinct from existing families.
