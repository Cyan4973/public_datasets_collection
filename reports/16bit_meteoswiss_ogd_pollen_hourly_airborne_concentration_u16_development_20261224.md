# MeteoSwiss OGD hourly airborne pollen concentration uint16 development

## Outcome

Accepted `meteoswiss_ogd_pollen_hourly_airborne_concentration_u16` after one repair cycle.

The recipe collects hourly mean airborne pollen concentration (grains/m³) from the MeteoSwiss national automatic pollen monitoring network. That network has run the automatic method since 2023-01-01.

This is the first airborne-pollen family in the corpus. The only other pollen material is the staging Neotoma fossil-pollen NISP candidate: sediment-core grain counts per depth level, a different process.

The repair changed only documentation and verification; the sample bytes are identical. The first submission called the zeros "genuine measured absences" and denied the fill warning. They are now documented as MeteoSwiss season-gated published values. The "1 grain/m³ lattice" claim was replaced by the observed taxon-specific particle steps. The index gained `nonzero_count`, and verify now re-checks `nonzero_count`, `missing_dropped`, `hours_without_row` and `negative_dropped`.

## Source and rights

- **Source:** MeteoSwiss Open Government Data, STAC collection `ch.meteoschweiz.ogd-pollen` on data.geo.admin.ch.
- **Files:** `ogd-pollen_<stn>_h_historical_2020-2029.csv` for the 15 stations of `ogd-pollen_meta_stations.csv`.
- **Pin:** each file is pinned by size and sha256 (STAC `file:checksum` multihash) as republished 2026-02-19.
- **Download:** 14,016,669 bytes of CSV, plus about 0.1 MB of metadata, STAC JSON and the terms page.
- **License:** CC BY 4.0. The terms of use say MeteoSwiss Open Data "may be reused without restriction ... even commercially" and are "published accordingly under the Creative Commons Licence CC BY 4.0". Attribution: "Source: MeteoSwiss".
- **STAC:** the collection declares `license: CC-BY` and names MeteoSwiss as producer and licensor.
- **Download checks:** `download.sh` requires both licence strings, cross-checks the metadata CSVs, and verifies every file against the live STAC checksum.

## Shape and conversion

Each natural record is one station × taxon hourly column. The taxa are the 7 h0 parameters:
- `kaalnuh0` alder
- `kabetuh0` birch
- `kacoryh0` hazel
- `kafaguh0` beech
- `kafraxh0` ash
- `kaquerh0` oak
- `khpoach0` grasses

The window is 2023-01-01 00:00 to 2025-12-31 23:00 UTC, which is the whole automatic era. The manual Hirst daily and annual data, the rolling `h_recent` and `h_now` files, and PJU (not in the station list, data only from 2024-07-15) are excluded.

Conversion rules:
- Values are published integers (Integer type, 0 decimals, unit No/m3), written unchanged as little-endian uint16 in time order.
- Columns are mapped by header name.
- Empty cells (missing) are dropped and counted, never imputed.
- Hours with no row are counted, not inserted.
- The single `-1` sentinel (PLU 2024-05-16 05:00, oak) is dropped and counted.

The integer values carry taxon-specific single-particle steps, which fit particle counts multiplied by per-taxon factors:

| taxa | step |
|---|---|
| alder, ash, oak | about 2.2 |
| grasses | about 3 |
| beech | about 3.6 |
| birch | about 7.6–8 |
| hazel, 2023–2024 | about 8 |
| hazel, 2025 | about 3 |

About 75% of all values are zeros that MeteoSwiss publishes network-wide outside each taxon's season. They are kept as the native published product: 0 is a value, and missing is an empty cell.

## Accepted output

- Samples: 105 (15 stations × 7 taxa), one primary series `pollen_hourly_grains_per_m3_u16`
- Primary values: 2,660,149
- Primary bytes: 5,320,298
- Values per sample: minimum 23,424, median 25,764, maximum 26,190
- Non-zero values: 390,594 (per sample 872 for PDS hazel up to 9,373 for PGE grasses)
- Zero fraction: 0.853 overall, per sample 0.610 (PSN grasses) to 0.965 (PDS hazel)
- Per-sample maximum: 161 (PDS oak) to 12,687 (PPY birch); distinct values 56 to 510
- Hours without a row per station: 114 to 2,814; empty cells per station, summed over taxa: 15 to 1,306; negative sentinels dropped: 1
- Strict v2: STRONG. Nearest family is `nist_ambench2018_in625_lpbf_thermography_radiant_temp_u16` at fdist 0.606; best_bf 20.10 (top op `zl.tokenize_numeric_sorted`); gap -1.02%.
- Fill warning: mode share of 0 is 0.856, justified by the season gating described above.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **Verify:** I re-ran `verify.sh`: verify_ok with 105 samples, 2,660,149 values, 5,320,298 bytes.
- **Build:** `build.sh` and `pollen.py` read only local files and make no network calls.
- **Bytes:** I decoded all 105 samples with `struct`; sha256, size, min and max match the index. Spread samples show:
  - plausible non-zero quantiles;
  - the documented taxon steps in their smallest values;
  - a physical diurnal cycle (grasses peak 12–14 UTC);
  - a consecutive-equal non-zero fraction of 0.07–0.11, so the values are not interpolated.
- **Duplicates:** I compared every station pair for each taxon. At most 11% of jointly active hours are exactly equal; log-correlation has median 0.31 and maximum 0.78. No near-duplicates.
- **Season gating, re-derived from the CSVs:** the builder's figures reproduce exactly.
  - 2,003,622 values (0.7532) fall on network-dead days.
  - Zero fraction on active days is 0.4051.
  - November: 204,092 values, none non-zero.
  - Birch has zero non-zero hours in Jan–Feb and Jun–Dec.
  - Shared last days: birch 12.05.2025 at 15/15 stations, beech 28.05.2024 at 15/15, oak 28.05 in 2024 and 2025 at 15/15.
- **Rights:** I read the CC BY 4.0 statement in the local terms page and the STAC licence and licensor fields.
- **Novelty:**
  - `novelty.py --terms` matches only this candidate and the unrelated Neotoma fossil-pollen candidate.
  - `--type`, `--instrument` and `--archive` each return 0 matches.
  - `--url` crashes inside the tool (an invalid IPv6 URL in another recipe), so I checked the source host by grep: no other recipe or registry row uses the MeteoSwiss OGD collection.
- **Docs:** every number in the README and manifest reproduces from the index. The manifest's "season boundaries are shared across the 15 stations" is slightly stronger than the data. The README's nuance (a few stragglers in other taxon-years) is the accurate statement, and the examples the manifest cites are all true.
