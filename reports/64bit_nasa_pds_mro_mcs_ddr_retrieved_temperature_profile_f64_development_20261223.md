# MRO Mars Climate Sounder DDR retrieved temperature float64 development

## Outcome

Accepted `nasa_pds_mro_mcs_ddr_retrieved_temperature_profile_f64`. The source is the NASA PDS Atmospheres Node archive of Mars Reconnaissance Orbiter Mars Climate Sounder (MCS) Level-2 Derived Data Records (DATA_SET_ID `MRO-M-MCS-5-DDR-V6.2`, Level 2 pipeline v6.2.1).

The family holds one quantity: the retrieved Martian atmospheric temperature T (K) on the fixed 105-level pressure grid of each limb-sounding profile. Its vocabulary neighbours are other atmospheric-profile families, none of them MCS:
- AIM SOFIE solar-occultation f64: Earth mesosphere, full-precision netCDF values.
- IGRA2 radiosonde temperature i16.
- Argo CTD f32.

Novelty is a new source (new instrument, planet and archive) in a known modality. It is not a new modality.

## Source and rights

- Source: https://atmos.nmsu.edu/PDS/data/MROM_2xxx/DATA/YYYY/YYYYMM/YYYYMMDD/YYYYMMDDHH_DDR.{TAB,LBL}, with the exact list pinned in `sources.tsv`.
- Products: 233, one per monthly volume. This is every MROM_2xxx volume listed in the data root. The archive itself has no volumes 2037–2039 (2009-09..11), 2213, 2235 or 2236.
- Download: 2,210,429,963 TAB bytes plus detached LBLs. Per-file SHA-256 values are pinned in `sources.tsv` and enforced by `download.sh` and `build.sh`.
- License: CC0-1.0. The NASA science-data license (https://science.data.nasa.gov/about/license) says: "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero." MRO and MCS are NASA/JPL, and none of the 233 labels carries a copyright, restriction or license notice.

## Shape and conversion

- **Natural record.** One PDS 4-hour DDR product, listed one row per product in each volume's `INDEX.TAB`. It holds 282–1,388 profiles × 105 levels.
  - A single profile has about 70 valid levels, which is below the median floor.
  - Taking the product as the sample follows the accepted IGRA2 (station file of soundings), AIM SOFIE (daily file of occultations) and SHARAD (radargram product) precedents.
  - Products are never concatenated, and profiles are never split.
- **Selection.** For each volume, the first complete product by file name. Partial products whose START..STOP span is under 3.5 h are skipped.
- **Regime check.** Each product must pass all of:
  - DATA_SET_ID `MRO-M-MCS-5-DDR-V6.2`;
  - ROW_BYTES 17954 and container layout 1050 / 161 / 105;
  - the exact header `Level 2 pipeline v6.2.1 processed with mode = 1 in 2D`;
  - a `Produced N profiles` count that matches the label ROWS.
- **Conversion.**
  - Column `T` (MCS_DDR2 column 3, START_BYTE 17, 8 bytes, "Temperature on the pressure surface (K)") is located by name.
  - Each token must have exactly 3 decimals, give back its milli-K digits under `round(v*1000)`, and lie in [80, 360] K.
  - Tokens are parsed with `float()` and packed little-endian float64 in stored order: profile-major, levels from high to low pressure.
  - `-9999` fill levels are dropped: 4,137,776, about 32% of levels.
- **Excluded columns.** Pres, T_err, the dust/H2O/CO2 opacities, Alt/Lat/Lon and the DDR1 header are not emitted.
- **Independent check.** `verify.sh` decodes every product again from the label's fixed byte layout and byte-compares each sample. It also checks the index fields, min/max from the stored float64, distinctness, duplicate hashes, floors and the manifest totals.

## Accepted output

- Primary series: `mcs_ddr_retrieved_temperature_k_f64` (float64, little-endian, ieee754)
- Samples: 233 (MROM_2001 2006-09-24 20h .. MROM_2239 2026-07-01 00h)
- Profiles: 123,079 (282–1,388 per product, median 410)
- Primary values: 8,785,519
- Primary bytes: 70,284,152
- Values per sample: min 20,585, median 32,184, max 79,188
- Fill levels dropped: 4,137,776 (per-product fill fraction 0.18–0.57)
- Value range: 90.000–272.534 K; 154,320 distinct milli-K values
- Strict v2: OK. best_bf 4.898 (`zl.delta_int`), gap 1.56%, nearest `dataverse_mst_phri_robot_handle_force_torque_f64:joint_angles_f64` at fdist 0.2917. No redundant, sibling-clone, fill or interleave flags.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS, no warnings.
- `bash staging/<id>/verify.sh` (run by me): `verify=ok samples=233 values=8785519 bytes=70284152 median_values=32184`. build.sh and verify.sh read only local files and make no network calls.
- I read `scripts/mcs_ddr.py` in full. Build parses lines; verify decodes the PDS fixed byte layout, so the second decode is genuinely different. The fill policy is the same in both.
- Fetched MCS_DDR1.FMT and MCS_DDR2.FMT from MROM_2100/LABEL. They confirm T at START_BYTE 17 / 8 bytes, in K, and column 1 as the level quality indicator (0 = valid; all kept rows are 0). Gqual in the DDR1 header takes values 0 and 6 (6 = "pointing incorrect, geometry fixed"), a geometry-correction flag and not a separate retrieval regime.
- Byte inspection with struct over all 233 samples:
  - 0 values off the 0.001 lattice; 0.80% float32-exact, so float64 is the honest width.
  - Histogram centred at 150–160 K, which is physically plausible.
  - Samples from 2006 to 2026: per-sample sd 16–30 K, median adjacent |dT| about 1.0–1.35 K, about one jump over 10 K per profile boundary, zlib about 2.5x, xz about 3.5x.
  - 1 of every 10 volumes checked: no all-fill or duplicate profiles.
- The 50 values at exactly 90.000 K (MROM_2095, MROM_2186) are upper-level retrieval-floor values with T_err of 13–115 K. They are present in the source and kept as printed.
- Scope: the live data root lists exactly 233 MROM_2xxx volumes ending at MROM_2239, and the index covers all 233.
- Novelty:
  - The atmos.nmsu.edu host appears in 5 accepted manifests (CIRS, APSS, Juno MWR, MEDA, NGIMS), none of them MCS.
  - The terms climate sounder, mro_mcs, mcs_ddr, MROM_2 and limb sounder have no hits outside this recipe.
  - Type, instrument and archive queries return 0.
  - `novelty.py --url` currently crashes in this checkout ("Invalid IPv6 URL" from an existing recipe's URL), so I grepped for the host by hand instead.
- Rights: I read the NASA license page myself and grepped all 233 labels for restrictive notices (0 hits). No credentials in any script.
- Minor wording, not material: the manifest origin version says "2023-2025 reprocessing", but the newest products (MROM_2237–2239) were created 2026-11-10 with the same v6.2.1 pipeline. The card's estimate of 460 samples at 2 products/month became 233 at 1/month, and the README and manifest correctly describe the realized scope.
