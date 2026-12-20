# Elexon BMRS CCGT Physical Notification level int16 development

## Outcome

Accepted `elexon_bmrs_pn_ccgt_physical_notification_level_mw_i16`, from anonymous per-BM-Unit queries to the Elexon Insights Solution (BMRS) API dataset `PN`.

This family is distinct from the accepted `elexon_bmrs_fuelinst_interconnector_flow_5min_i16`, which holds metered 5-minute interconnector flows from FUELINST. This recipe preserves each generator's own declared output schedule (Physical Notification) as submitted to the GB Balancing Mechanism, at its native piecewise-linear breakpoints. It is also distinct from `epa_campd_hourly_unit_gross_load_mw_u16`, which is metered hourly load of US units. Strict v2 measures that family at fdist 0.57 and does not count it as a clone.

## Source and rights

- API: `https://data.elexon.co.uk/bmrs/api/v1/datasets/PN/stream?from=Y-01-01T00:00Z&to=Y+1-01-01T00:00Z&bmUnit=<unit>`, called with anonymous HTTPS and gzip encoding.
- Units: all 61 BM Units with `fuelType == "CCGT"` and an Elexon BM Unit id in `/reference/bmunits/all` as fetched 2026-12-20. That is 53 `T_` and 8 `E_` units; the list (2,204,962 B, sha256 `8dab84c9…6260efb`) is pinned in `sources.tsv`.
- Requests: 549 (61 units x 2017-2025), totalling 183,403,983 B gzip. The per-file sha256 values are in `downloads/<id>/SHA256SUMS`. 9 unit-years were empty because the unit was not yet registered.
- Licence: Elexon licence to use BMRS data. It is worldwide, royalty-free, perpetual and non-exclusive, and allows copying, publishing, distribution, adaptation and commercial exploitation. The attribution is required: "Contains BMRS data © Elexon Limited copyright and database right [year]". The licence defines BMRS Data as data made available on the Insights Solution website, and data.elexon.co.uk/bmrs is that solution's API.

## Shape and conversion

Each natural record is one BM Unit over one UTC calendar year of PN segments `(timeFrom, timeTo, levelFrom, levelTo)`. Each unit-year is exactly one API call. The conversion is:

1. Decode the gzip body and parse it with stdlib `json`.
2. Keep the segments whose `timeFrom` lies in the year.
3. Drop exact duplicates on `(timeFrom, timeTo, levelFrom, levelTo)`.
4. Sort by `(timeFrom, timeTo)`.
5. Emit every `levelFrom` and then the final `levelTo` as little-endian int16.

Nothing is scaled, resampled to a time grid or filled. Breakpoint times are not part of the payload. Gap runs are written to the auxiliary `filtered/<id>/gap_layout.jsonl`.

A unit-year is kept only if it passes all of these rules, applied identically by build and verify:

- coverage ≥ 0.90
- active_share (share of levels with |MW| > 5) ≥ 0.50
- at least 20 distinct levels
- mode_share ≤ 0.80
- at most 10 overlaps
- all levels integral and within int16

Exclusions (one unit-year can have several reasons): active_share 265, mode_share 125, distinct 61, coverage 4, no data 9. 11 pinned units never pass, mainly units in reserve or used as peakers.

## Accepted output

- Primary samples: 269, from 50 BM Units (21 samples from `E_` units)
- Samples per year: 2017 44, 2018 39, 2019 37, 2020 20, 2021 35, 2022 36, 2023 27, 2024 15, 2025 16
- Primary values: 5,964,478
- Primary bytes: 11,928,956
- Values per sample: minimum 16,606, median 19,435, maximum 54,605
- Value range: 0..1,265 MW, 1,265 distinct values, no negatives
- Over kept samples: 5,681 gaps, 0 overlaps, 0 duplicate records, 339,193 level discontinuities, 8,657 dropped sloped end levels (0.15%)
- Aggregate SHA-256 of the samples concatenated in index order: `8743a10f15e84f336faed150dc619223078caf0ef2fbe52a1df59baaac9b7993`
- Strict v2: STRONG. The nearest family is `nyc_311_descriptor_u16` at fdist 0.538; gap_pct is -4.31; best_bf is about 277 (top op `zl.range_pack`). There are no redundant series and no sibling, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** `verify.sh`, run by the judge, reports samples=269, values=5,964,478, bytes=11,928,956, errors=0.
- **Build inputs:** `build.sh` and `pn.py` read only local files; the scripts contain no network imports and no credentials.
- **Download log:** 549/549 files, no rejected bodies, no drift in the reference list.
- **Bytes:**
  - All 269 samples decoded with struct `<h`; the sizes match the index and all 269 hashes are unique.
  - Zero (unit offline) is 29.8% of values and the mode in 246 samples. Mode share is at most 0.4995 in every sample. 57% of values exceed 255.
  - The sequences show genuine plateaus, minute-level ramps (e.g. 0,4,13,22,31,40) and dispatch dips.
- **Independent re-derivation:** T_PEMB-11 2023 and T_SPLN-1 2017, re-derived from the raw gzip JSON, match the stored samples byte for byte. All levels are JSON ints.
- **Near-duplicates:** across 194 same-station same-year pairs (PEMB, GRAI, STAY, CARR, SVRP, SCCL, WBURB, …), the highest agreement on aligned non-zero half-hours is 0.547. These are not clones.
- **Low-information samples (noted, not blocking):** 10 samples are near-flat (fewer than 500 runs): E_FAWN-1 (Fawley refinery CHP) and T_GRMO-1 (Grangemouth CHP). They are genuine schedules, pass the uniform rules and make up about 3.7% of samples. The median sample has about 4,900 runs and compresses about 7x with zlib.
- **Rights:** the saved licence page was read directly; the grant and the Insights Solution definition cover this API.
- **Novelty:** `novelty.py --terms` matches only the FUELINST sibling. `--url` crashes on a malformed URL in another recipe, so the URL check was done by manual grep (only FUELINST uses data.elexon.co.uk). The breadth keys have no matches.
- **Minor stale text, not blocking:** the manifest's semantic_meaning still quotes the probe figure (~0.05%) for dropped sloped end levels; the realized figure is 0.15%. The README's "Expected ~200-300 MB" download estimate compares with 183 MB realized.
