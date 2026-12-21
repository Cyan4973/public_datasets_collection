# EBAS/ACTRIS SMPS aerosol number size distribution float64 development

## Outcome

Accepted `ebas_actris_smps_aerosol_number_size_distribution_f64`: one primary series, `ebas_smps_pnsd_amean_f64`. It holds the hourly arithmetic-mean aerosol particle number size distribution dN/dlogDp (1/cm3) measured by Scanning Mobility Particle Sizers (SMPS) at ACTRIS/EMEP/GAW stations, as published in EBAS Level 2.

This is the corpus's first EBAS/NILU material and its first aerosol size-distribution family. Novelty kind is `new_source` (new archive and new measured quantity). The 2-D spectrum-by-time float64 shape itself is already represented (NDBC wave spectral density, RBSP particle flux). Strict v2 rates it STRONG: the nearest family is `cfpb_hmda2023_lar_closing_costs_f64` at fdist 0.437.

## Source and rights

- Source: NILU THREDDS/OPeNDAP, `ebas_doi` tree (`thredds.nilu.no/thredds/dodsC/ebas_doi/<c1c2>/<c3c4>/<c6c7>/<DOI>.nc`). Each file is a versioned EBAS DOI dataset (prefix 10.48597, publisher NILU EBAS).
- Selection (discover.sh, 2026-12-20):
  1. DataCite lists 7,759 PNSD DOIs; 2,970 are latest versions.
  2. A DAS crawl finds 1,852 `smps` files, 305 of them explicit Level 2 with an amean variable, and 254 with a single d_D grid.
  3. Greedy non-overlapping coverage per station leaves 182; dropping files under 720 h leaves 173.
  4. Files on the 3-decimal lattice: 46, pinned in files.tsv with a probe-slice SHA-256 each.
- License: CC BY 4.0. Every pinned file's DAS carries the global `license` and the variable `ebas_data_license` set to `https://creativecommons.org/licenses/by/4.0/`. The DataCite record for the DOIs declares `rightsIdentifier cc-by-4.0`.
  - The main `thredds.nilu.no/ebas` catalog was deliberately not used: most of its SMPS files still cite older ACTRIS/EMEP/EUSAAR data-policy URLs.

## Shape and conversion

- **Natural record:** one EBAS DOI data file (station x instrument x processing period); one sample each.
- **Payload:** the native NetCDF Float64 variable `v_particle_number_size_distribution_amean[d_D][time]`.
  - It is fetched as OPeNDAP DAP2 time hyperslabs of at most 1,048,576 values (62 requests).
  - Each response is validated structurally: DDS declaration and dataset path, `\nData:\n`, two equal XDR length words equal to D*n, exact byte length.
  - Rows are reassembled in native row-major `[d_D][time]` order and byte-swapped bit-exactly from big- to little-endian. Nothing else changes.
- **Not emitted:** percentiles, qc flags, the time map and metadata strings. Per-file diameter grids go to `filtered/` only.
- **Missing values:** NaN, the declared `_FillValue`, is kept in place. Build and verify both treat as fatal a NaN share above 50%, fewer than 1,000 finite values, infinite values, or a lattice violation on the full array.

## Accepted output

| Quantity | Value |
|---|---|
| Primary samples | 46 |
| Stations | 15 (CZ0003R 11, CZ0004B 10, DE0054R 4, DE0043G 3, DE0056R 3, KR0100R 3, DE0003R 2, DE0007R 2, DE0069B 2; CH0001G, DE0002R, DE0063K, DE0067K, DE0068B, FR0022R 1 each) |
| Coverage | 2009-07 to 2026-01-01 |
| Diameter bins | 28-127 per file (~5-980 nm) |
| Hours per file | 1,142-43,848 |
| Primary values | 38,867,520 |
| Primary bytes | 310,940,160 |
| Sample size, min / median / max | 65,360 / 621,960 / 5,568,696 values |
| NaN share | 10.54% overall, 39.9% max per file |
| Download | 313,240,644 bytes |
| Aggregate SHA-256 (`sha256_concat`) | `15e3a7cdd774565bd816d8d7fde0ba5fea54258cde67748c4a66f66fc816b7e1` |

## Judge checks

- **Mechanics:** `gate.py` PASS with no warnings.
- **Reproducibility:** I ran `verify.sh` myself and it passed. It independently:
  - re-decodes every chunk with struct and byte-compares each sample;
  - cross-checks the first 10 hours against the server ASCII rendering;
  - re-checks DAS license and semantics, the NaN and lattice policy, index hashes, counters and min/max, and manifest totals.
- **build.sh is local-only:** it reads only `.data/downloads`. No credentials appear in any script.
- **Lattice:** all 46 samples decoded with struct; zero off-lattice non-zero values at the 0.001 quantum.
  - The thousandths digit is near-uniform in 45 files.
  - FR0022R K7WP-6ZGC uses 507 of the 1000 possible fractions (consistent with scan averaging), still on the 0.001 quantum. Accepted as the same regime.
- **Value ranges:** typical magnitudes are 1e1-1e4. Per-bin medians have a physical size-distribution shape (small at both ends of the size range, 1e3-3.5e3 mid-range).
  - Rare published Level-2 outliers are kept: max 1.96e7 in CZ0004B XWV6-MAAD, 63 values above 1e6 and min -706,239 in CZ0003R 3Z67-HQZ3.
- **NaN:** a single canonical bit pattern (0x7ff8000000000000), 4,098,470 values.
- **Duplicates:** no identical bin rows within any sample and no identical 48-hour windows across samples. Within each station, the files.tsv time coverages do not overlap.
- **Chunk reassembly:** relative change across download-chunk boundaries (0.03-0.28) matches within-chunk change, so the rows are aligned correctly.
- **Rights:** read the GB8Q-5KCN DAS (global and variable CC BY 4.0) and its DataCite record (cc-by-4.0, SPDX).
- **Novelty:** `novelty.py --url` crashes on an unrelated existing recipe URL (`urlparse` "Invalid IPv6 URL"). The terms-only run matched only substrings and this recipe. Grep of datasets/, the registry and the ledger found no EBAS/NILU/SMPS entry. `--type/--instrument/--archive` returned 0/0/0.
- **Strict v2:** STRONG. No redundant series, sibling clones, fill warnings or interleave warnings.
- **Cosmetic only:** the README rounds the diameter span to "~6-800 nm" and the extreme value to "~1.5e7". Realized values are ~5-980 nm and 1.96e7. This does not affect acceptance.
