# Energinet EDS private-household hourly consumption uint32 development

## Outcome

Accepted `energinet_eds_private_consumption_heating_hourly_wh_u32`. It holds 48 UTC calendar months (2021-01 to 2024-12) of the Energinet Energi Data Service dataset `PrivateConsumptionHeatingHour` (datasetId 131). The values are DataHub smart-meter hourly electricity consumption of Danish private households, summed per cell. A cell is one municipality × BBR housing category × BBR heating category.

This is the first family from Energi Data Service. It is also the first municipality-level DataHub aggregate in the corpus. Energy-load material already exists at 32 bits (`electricity_load_diagrams_uci`, downstream `power_global_*`) and at 16 bits (LCL, IDEAL, UK-DALE), so the novelty is a new source in a known modality.

The byte structure differs from those single-entity load curves. Each sample is a time-major cross-section of about 640 cells spanning five orders of magnitude, repeated every hour, with diurnal and seasonal cycles. Strict v2 rated it OK:
- nearest fdist 0.2408 (to `sec_submission_size`, not an energy family);
- best_bf 1.46, top operation `zl.sparse_num`;
- transformer gap -3.77 %.

## Source and rights

- Source: `https://api.energidataservice.dk/dataset/PrivateConsumptionHeatingHour/download?format=csv`, one request per UTC month. Each request uses `timezone=UTC`, the column projection `TimeUTC,MunicipalityCode,HousingCategory,HeatingCategory,ConsumptionkWh` and the explicit sort `TimeUTC, MunicipalityCode, HousingCategory, HeatingCategory asc`.
- Downloaded: 48 CSVs, 1,418,533,752 bytes. Each month is sha256-pinned in `months.tsv`.
- Stability: the values are those served in December 2026, after the 2025-10-07 DataHub 3.0 migration. The publisher can revise data up to 6 months back, so only months that have been final for more than 18 months are collected.
- License: CC BY 4.0, per https://www.energidataservice.dk/terms-and-conditions: "Data published on Energi Data Service is subject to the conditions of Creative Commons CC-BY 4.0." The exceptions are five price datasets only. Attribution: "Source: Energinet (www.energidataservice.dk)".
- Privacy: the publisher anonymises the cells (at least 20 meters per cell, 60 % dominance rule; offending cells are merged). No household-level data is present.

## Shape and conversion

- **Natural record:** one UTC calendar month of the table, all rows in published order.
- **Conversion:** `ConsumptionkWh` is printed with 6 decimals, of which only the first 3 are ever non-zero (checked on every value). It is converted exactly as `Wh = whole*1000 + first 3 decimals` and written as little-endian uint32. No rows are dropped, imputed or re-sorted.
- **Validation:** download, build and verify all reject a month on any of:
  - a wrong BOM or header;
  - a bad field count;
  - a time outside the month;
  - a bad municipality code;
  - an order break or a duplicate 4-column key;
  - a missing hour;
  - a truncated last hour;
  - an off-lattice or out-of-range value.
- **Kept as published:**
  - merged cells (heating category `-`, 146 rows);
  - one published zero (2021-05-30 11:00, municipality 825);
  - the 2021-09-07 22:00 to 2021-09-08 21:00 UTC day, which has only 306 cells per hour. The index records this as `reduced_cell_hours = 24`.

## Accepted output

- Series: `eds_private_household_consumption_wh_u32` (primary, native_numeric, uint32 LE)
- Samples: 48 (one per month)
- Values: 22,624,194
- Bytes: 90,496,776
- Sample size: 429,744 (2021-02) to 488,058 (2024-03) values; median 473,232
- Value range: 0 to 111,927,257 Wh
- Values above 65,535: 68–87 % per sample
- Distinct values: 330,741–403,022 per sample
- Cells per hour: 620–659, except the 24 reduced hours of 2021-09 (306)

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **Verify:** I ran `verify.sh` myself (71 s). The independent csv/Decimal re-derivation matched every sample byte for byte. All 48 source sha256 pins matched. Index fields, min/max, manifest totals, degeneracy and upper-byte checks passed, and all samples are pairwise distinct.
- **Build is local:** `build.sh` and its scripts read only `.data/downloads`. There is no network code and there are no credentials.
- **Bytes and width:** I inspected 5 months with `struct`. 0.4–0.9 % of values are at or above 2^24, so 32 bits is honest. 25–35 % of values end in 0 (10 % expected), because some meters report at 0.01 kWh. That is native source precision, not a remap.
- **No time aggregation or copying:** per-cell consecutive-equal values are about 0.015 %, the longest run is 2, and no hour duplicates another.
- **Physical sanity:** summing all cells per hour gives about 1.46 GWh/h in January and 0.81 GWh/h in July (about 1.1 and 0.6 TWh/month), with the evening peak at 16–17 UTC. That matches Danish household consumption of roughly 10 TWh/yr.
- **Categories:** 98 municipalities (101..860); housing categories {Parcel- og rækkehuse, Andet, Etageejendom, Fritidshuse, Ukendt}; heating categories {Andet, Elvarme eller varmepumpe, `-`}. There are no national total or summary rows.
- **Rights:** I fetched the terms page and the API metadata myself. CC BY 4.0 covers this dataset and the anonymisation is documented.
- **Novelty:**
  - `novelty.py --terms` finds no source matches beyond this recipe and its ledger row; "datahub" also hits the unrelated US DOT NGSIM DataHub.
  - The `--url` mode crashed on a bracketed URL elsewhere in the corpus (a tool bug), so I grepped `datasets/`, staging manifests, the registry and the ledger for the host instead: no matches.
  - `--type/--instrument/--archive`: 6 families share `energy_load_series`; none share the instrument line or archive.
- **Not blocking (text only):**
  - The manifest says "about 635-653 cells per hour"; the realized range is 620–659 plus the 306-cell day.
  - The README says values span "3 to 8 decimal digits"; the maximum has 9.
  - The 2021-09 reduced day is partial municipality coverage (only 36 municipalities have Andet/Andet cells) rather than purely coarser merged cells.
