# USDA FIA TREE_GRM_COMPONENT net annual cubic-foot growth float64 development

## Outcome

Accepted `usda_fia_tree_grm_component_annual_net_cuft_growth_f64`. It is one native float64 series holding the FIADB `TREE_GRM_COMPONENT.GROWCFAL_FOREST` column: per-tree net annual growth of sound cubic-foot stem-wood volume, all-live trees, forest land.

The family is distinct from the two accepted FIA recipes:
- `usda_fia_ca_tree_measurements_f32`: static TREE-table measurements, California only.
- `usda_fia_p2veg_subplot_structure_cover_pct_u8`: understory cover percent.

This recipe reads a different DataMart table and a different quantity: the remeasurement-derived growth increment of each tree. Nothing local or downstream reads this table at any width.

## Source and rights

- Source: USDA Forest Service FIA DataMart, `https://apps.fs.usda.gov/fia/datamart/CSV/{ST}_TREE_GRM_COMPONENT.zip`, 50 US states.
- Pins: exact size, Last-Modified (2026-12-16/17) and sha256 for all 50 ZIPs in `resources.tsv`. Total download is 527,037,175 bytes (HI 298,690 B to MN 38,730,075 B).
- `FIA_ACCEPT_REFRESH=1` is the only path that accepts an upstream re-export.
- License: CC0 1.0. The data.gov record "Forest Inventory and Analysis Database" (U.S. Forest Service) lists the distribution "FIA Datamart" (accessURL `https://apps.fs.usda.gov/fia/datamart/datamart.html`) with license `https://creativecommons.org/publicdomain/zero/1.0`. Its rights text says: "The U.S. Forest Service waives copyright and related rights in the work worldwide through the CC0 1.0 Universal Public Domain Dedication".
- Column semantics come from the FIADB User Guide v9.3, §3.3, as reproduced in `lowfloor-data/pyfia` `reference/fia_handbook/fia_section_3_3_tree_grm_component.md`. The fs.usda.gov PDF returns 403 to automated clients. The guide defines GROWCFAL_FOREST as "Net annual sound cubic-foot stem wood growth of a live tree for the all live estimation type on forest land … (for trees on remeasured plots, (V2 - V1)/(T2 - T1)) … Because this value is net growth, it may be a negative number", with Oracle type NUMBER(13,6).

## Shape and conversion

- Natural record: one published state table (the DataMart file unit, all GRM evaluations), the same boundary as the accepted FIA P2VEG recipe. Rows are individual trees, far below the median floor.
- Columns are looked up by header name. All 50 headers equal the pinned 78-column header.
- Each non-blank GROWCFAL_FOREST cell goes through `float(text)`, then checks: finite, at most 6 decimals, an exact `Decimal(repr(v)) == Decimal(text)` round-trip, and |v| ≤ 10,000. It is then written with `struct.pack('<d')` in published row order.
- Blank cells (NOT USED or absent all-live forest-land component) are skipped and counted: 6,860,875.
- Not emitted: sibling growth, removal and mortality columns, TIMBER variants, TPA expansion factors, diameters, CNs and dates.

### Interior West modeled rows

- Location and size: AZ, CO, ID, MT, NM, NV, UT and WY publish rows with component `N/A - MODELED` (763,306 values, all non-negative) and `MORTALITY0` (71,409 values, all negative). Together that is 8.6% of all values and 58-93% of each of those 8 samples (NV 93%).
- Handbook basis: it lists `MORTALITY0` as "applicable only in … modeled GRM estimates" and `N/A - MODELED` as an annual-to-annual component code. The GROWCFAL_FOREST definition gives the two-visit formula only "for trees on remeasured plots".
- In the data: in NV and CO the modeled rows are single-visit trees (empty PREV_TRE_CN, created 2022) on plots that never overlap the remeasured SURVIVOR plots. Their magnitudes match the regional survivors (CO median 0.107 vs 0.102 ft3/yr).
- Conclusion: they are the source's documented estimation path for the same column, unit and lattice. A component filter is therefore not required.

## Accepted output

| measure | value |
|---|---|
| Primary samples | 50 (one per state) |
| Primary values | 9,711,757 |
| Primary bytes | 77,694,056 |
| Minimum sample | 6,120 values (HI) |
| Median sample | 164,735.5 values |
| Maximum sample | 667,045 values (GA) |
| Overall negative share | 14.25% |
| Overall f32-exact share | 0.50% (tracks the exact-zero share) |
| Lowest per-state distinct count | 5,988 (HI) |
| Highest per-state mode share | 2.8% (AK zeros) |
| Extraction ratio | 0.147 (77.7 MB kept of 527 MB ZIP) |
| Strict v2 verdict | OK |

Strict v2 detail: best_bf 2.484 (`zl.tokenize_numeric_sorted`), gap_pct +5.82. The nearest family is `sensorless_drive_diagnosis_uci:sdd_feat_028` at fdist 0.128 (d_bf 17.0%, c_top3 0.317, so not a clone). There were no redundant-series, sibling, fill or interleave flags.

GRM component breakdown of kept values:

| component | values |
|---|---:|
| SURVIVOR | 6,207,373 |
| INGROWTH | 1,289,778 |
| N/A - MODELED | 763,306 |
| MORTALITY1 | 630,002 |
| CUT1 | 599,089 |
| MORTALITY0 | 71,409 |
| DIVERSION1 | 65,710 |
| REVERSION2 | 56,255 |
| REVERSION1 | 17,249 |
| MORTALITY2 | 6,378 |
| CUT2 | 4,719 |
| DIVERSION2 | 489 |

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` PASS, no warnings.
- **Verify:** ran `verify.sh` myself: `verify_ok samples=50 total_bytes=77694056`. It re-derives every sample independently (csv.DictReader + Decimal) and checks bytes, sha256 and index fields.
- **Local-only build:** `build.sh` and `scripts/build_samples.py` read only the local ZIPs. No network code or credentials in build, verify or validate scripts.
- **Pins:** the download log shows 50 `ok` lines totalling 527,037,175 bytes, with no WARN, FATAL or refresh. All 50 `resources.tsv` sha256 values equal the driver-written `SHA256SUMS`. `ingest_stats.json` reports no header drift.
- **Bytes (10 states):** decoded HI, RI, VT, GA, NV, ID, AK, CA, MN and WY with `struct` in `/tmp/autocollect/<id>/`.
  - Every value is exactly on the 1e-6 lattice.
  - Medians are 0.03-0.34 ft3/yr; tails run from -896 to +229.
  - Consecutive duplicates are at most 0.3%; all 50 sample sha256 values are unique.
  - `float_format=ieee754` in the manifest and every index row.
- **Table structure:** parsed the NV, CO and VT ZIPs independently.
  - TRE_CN is unique per table, so there is no row duplication.
  - Modeled components are confined to the 8 Interior West states and sit on plots disjoint from the remeasured plots.
- **Rights:** opened the data.gov FIA record myself and confirmed the CC0 license on the "FIA Datamart" distribution and the USFS rights statement.
- **Semantics:** read the handbook text on GitHub (`gh api`) to confirm the column definition, the NUMBER(13,6) type and the modeled-GRM component codes.
- **Novelty:** `novelty.py --url` crashes on a pre-existing manifest URL ("Invalid IPv6 URL"), so I grepped manually.
  - TREE_GRM and GROWCFAL appear nowhere in datasets/, other staging recipes or the registry; the only ledger hit is this candidate's own row.
  - `--type/--instrument/--archive` return 0/0/0.
  - Downstream holds only the 32-bit CA TREE FIA family and nothing at le-u64.
- **Breadth:** reviewed the driver's Strict v2 output; all four flag lists are empty.

Minor documentation note for future touch-ups: README and manifest say the user guide could not be quoted. The v9.3 text cited above now confirms the column definition and the modeled-GRM codes.
