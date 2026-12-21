# AMPds2 sub-meter apparent power factor uint8 development

## Outcome

Accepted `dataverse_ampds2_submeter_apparent_power_factor_u8`. The recipe holds the per-minute apparent power factor (APF = P/S) of every electricity meter in AMPds2, stored as uint8 hundredths. AMPds2 is the Almanac of Minutely Power dataset v2 (Makonin et al., SFU), covering one house in Burnaby, BC.

Power factor is a new quantity for the corpus at any width. The residential-metering families already accepted (`household_power_uci` sub-metering Wh, `ceda_ukdale_iam_appliance_power_u16`, `edinburgh_ideal_household_mains_apparent_power_1hz_u16`, `nz_emi_metered_reactive_power_net_kvarh_i32`) all carry power or energy magnitudes, not the dimensionless P/S ratio. Novelty kind: `new_quantity`. The modality, residential metering, is already known.

## Source and rights

- Source: Harvard Dataverse doi:10.7910/DVN/FIE0S4, version 3.1, RELEASED 2020-01-16.
- Files: the 21 per-meter ingested tabular files `Electricity_<METER>.tab` (12 columns, 1,051,200 rows each).
- Fetch: the APF column only, through the public anonymous access API `/api/access/datafile/<id>?variables=<varId>`. That is about 4.5-5.2 MB per meter and about 102 MB in total, including the version JSON and the DDIs.
- License: CC BY 4.0, given in the dataset-level `termsOfUse`: "Creative Commons Attribution licence (CC-BY) see https://creativecommons.org/licenses/by/4.0/ ... You must cite: Makonin, S. et al. ... Sci. Data 3:160037 doi: 10.1038/sdata.2016.37 (2016)."
  - The structured `license` field is null and `termsOfAccess` is null.
  - `fileAccessRequest` is false, and every `Electricity_*.tab` file has `restricted=false`.
  - `download.sh` aborts unless it finds the version, the release state, the CC BY 4.0 URL and the citation.
- Safety: electricity readings only, with no personal identifiers. The house owner published the dataset.

## Shape and conversion

- Natural record: one meter's complete 2-year minutely record, 1,051,200 rows. The DDI reports `vald=1051200` and `invd=0` for every meter, so the record is gap-free.
- Meters: 18 breaker circuits, 2 sub-panels (GRE garage, RSE rental suite) and the whole house (WHE).
- Conversion: `v = round(APF*100)`, which is exact on the meter's native 0.01 lattice and reversible as `x = v/100`. Values are written in source row (time) order.
  - Empty, NaN, off-lattice or out-of-range values are fatal. Nothing is filled.
- Content pin: subsets are generated on the fly, so they have no static checksum. Instead, the UNF v6 of each downloaded column must equal the fingerprint in the DDI, which also pins row order. The column mean and min/max must also match the DDI.
- Excluded:
  - DPF, which is near-binary and would be a sibling clone;
  - the other 10 columns;
  - the multi-meter `Electricity_I/P/Q/S.tab` matrices;
  - the billing and monthly tables;
  - the water and natural-gas files.

## Accepted output

- Primary series: `ampds2_meter_apf_hundredths_u8`, uint8.
- Samples: 21. Each holds 1,051,200 values; median 1,051,200.
- Primary values and bytes: 22,075,200.
- Distinct codes per meter: 22 (EQE, UTE) to 101 (FGE).
- xz ratio per meter: 0.0138 (DWE) to 0.3917 (RSE).
- Fill-dominated meters (one code at 80% or more): DWE (code 100, 97.8%), CWE (100, 97.1%), WOE (0, 97.1%) and DNE (100, 86.7%). These values are the native no-load readings. They are documented in the README and kept.
- Aggregate SHA-256 of the samples concatenated in file-name order: `071051586bfcce4f86548d4432c3a18e1fdd35f38ea2aabbcd30e28719b2975f`.
- Strict v2: OK.
  - best_bf 5.59, top op `zl.sparse_num`, gap_pct -0.19.
  - The nearest family is `worldbank_len_dmsp_ols_night_vis_u8` at fdist 0.2528.
  - No redundant series, no sibling clones and no interleave warnings. The fill warning (max mode share 0.9722 over 6 spaced files) is justified above.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I ran it myself and it passed.
  - All 21 UNFs it recomputes with Decimal equal the pinned DDI UNFs.
  - Every `.bin` equals the independently re-derived bytes.
  - The index fields and manifest count/size match.
- **Network use:** `build.sh` and `verify.sh` use only local files. There are no credentials in any script.
- **Bytes**, inspected with standard-library Python:
  - Per-meter means match the DDI means.
  - Continuous loads never hold one value long (longest runs: EQE 22 min, WHE 51, HPE 195), so gaps were not forward-filled.
  - Long runs of 100 appear at the same time in the washer, dishwasher, dining-plug and TV meters while continuous meters keep varying. This matches real idle and vacation periods.
  - Only 6 minutes show all continuous meters at zero, which fits short outages.
  - The daily profiles are real: WHE rises in the evening, TV peaks at 22h, and the fridge cycles.
- **License:** confirmed by reading `termsOfUse`, `termsOfAccess` and the per-file `restricted` flags in the downloaded v3.1 JSON.
- **Novelty:**
  - `novelty.py --terms` returned only this candidate's own rows.
  - `--type` and `--instrument` returned 0.
  - `--vocabulary` has no power-factor type.
  - `novelty.py --url` crashes on a bracketed URL in an existing recipe (tool bug). I replaced it with a grep of `datasets/`, the registry, the ledger and the audit for the DOI and terms, which found nothing.
- **Scope:** one house is the main caveat. Rule 4 targets scopes that stay tiny, and this one is 22 M values over 21 distinct loads, the whole AMPds2 per-meter population.
