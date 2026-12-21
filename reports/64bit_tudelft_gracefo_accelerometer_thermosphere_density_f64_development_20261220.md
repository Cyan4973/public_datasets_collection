# TU Delft GRACE-FO thermosphere density float64 development

## Outcome

Accepted `tudelft_gracefo_accelerometer_thermosphere_density_f64`. The recipe holds the thermospheric neutral mass density that TU Delft (Siemes, van den IJssel, Doornbos et al.) derives from GRACE-C (GRACE-FO 1) SuperSTAR accelerometer non-gravitational accelerations, processing version v02c.

This is the first thermosphere density family in the corpus. It is distinct from `gracefo_l1b_ach1b_transplant_accelerometer_f64`, which holds raw JPL L1B linear accelerations of GRACE-D in m/s². This recipe holds the output of a full aerodynamic and radiation-pressure inversion, in kg/m³.

## Source and rights

- Source: http://thermosphere.tudelft.nl/data/version_02/GRACE_FO_data/
- Files: 96 `GC_DNS_ACC_YYYY_MM_v02c.zip` monthly products, 2018-05..2026-04.
  - The pins in `files.tsv` give size, Last-Modified, ETag and sha256 for every file.
  - The license text `License_CC_BY_4.txt` is also pinned.
  - Total: 819,609,869 bytes.
- License: CC BY 4.0.
  - Every data file header states that the thermosphere neutral density and crosswind data are licensed under CC BY 4.0.
  - The homepage states: "Density and wind data for the CHAMP, GRACE, GOCE and Swarm satellites are freely available under Creative Commons licence CC BY 4.0."
  - `data/README.txt` states: "We distribute the density and crosswind data under Creative Commons Attribution 4.0 International (CC BY 4.0) license."
  - Only the satellite geometry, aerodynamic and radiation-pressure models are CC BY-NC-SA 4.0, and none of them is used.
- Citation: Siemes et al. (2023), J. Space Weather Space Clim. 13, 16, doi:10.1051/swsc/2023014.

## Shape and conversion

- **Natural record.** Each natural record is one monthly product file. A sample is the full column 9 (`dens_x`, e15.8, kg/m³) in time order at 10 s cadence.
- **Parsing.**
  - Rows follow the fixed format `(a27,1x,f10.3,…,e15.8,1X,e15.8,1X,f4.1,1X,f4.1)`, 112 characters per row.
  - Each e15.8 decimal is converted to the correctly rounded IEEE-754 float64 and stored little-endian.
  - The parser checks that each double re-renders to the identical 8-significant-digit string.
- **Excluded columns.** Column 10, the running orbit average, is a smoothing of column 9 and is not emitted. Geometry columns are not emitted either.
- **Missing values.** Data are kept as published, and time gaps stay gaps.
  - The 2,632 non-positive densities come from the accelerometer noise floor in 18 solar-minimum months, and they are kept.
  - The only drop covers 12 rows whose density field is the literal Fortran `-Infinity`: 5 rows on 2022-10-26 and 7 on 2022-11-22.
  - All 12 are flagged 1.0, have a finite running mean, and are followed by a real data gap.
  - The drop is enforced identically by build and verify and counted per sample in the index field `dropped_neg_infinity_rows`. Any other non-numeric token is fatal.
- **Auxiliary series.** `density_flag_u8` is the column 11 flag (0/1), aligned 1:1 with the primary. It does not count toward acceptance; only 3 rows are flagged.
- **Exclusions.** v02/v02b, the GC_WND crosswind files and other satellites are excluded.

## Accepted output

- Primary series `density_kg_m3_f64`:
  - Samples: 96
  - Values: 24,846,101
  - Bytes: 198,768,808
  - Minimum sample: 22,440 values (partial first month, mission start 2018-05-29)
  - Median sample: 266,214.5 values
  - Maximum sample: 267,840 values
  - Value range: -3.275e-14 .. 8.830e-12 kg/m³
  - Distinct values: at least 99.0% of each sample
  - float32-exact values: 0
  - Aggregate decoded SHA-256 (primary samples concatenated in month order): `38728b536ac614c9b6ca74339171f625ebf2a5134a6055ddbb2dfada3c53e8c3`
- Auxiliary series `density_flag_u8`: 96 samples, 24,846,101 bytes.
- Strict v2: STRONG.
  - best_bf 2.34 (`zl.delta_int`), production gap -29.3%.
  - Nearest family is `ecosis_cabo_leaf_reflectance_transmittance_f64` at fdist 0.072, d_bf 0.49, c_top3 0.57, so not a clone.
  - No redundant, sibling, fill or interleave warnings.

## Judge checks

- **Gate.** `gate.py staging/<id>` passes with no warnings.
- **Verify.** The judge re-ran `verify.sh`: exit 0, 96/96 files verified.
  - The verifier is independent of the build parser: whitespace tokens and exact `Fraction` conversion.
  - Samples are compared byte-for-byte, and -Infinity counts are cross-checked against the index.
- **Local-only build.** `build.sh`, `build.py` and `verify.py` make no network calls and read only `.data/downloads` and `files.tsv`. There are no credentials in any script.
- **Bytes.** The judge inspected 9 samples with `struct`, spanning 2018-05..2026-04.
  - Values run about 1e-14 at solar minimum and about 1e-12 at solar maximum, plausible for ~490–520 km.
  - The series is smooth (median lag-1 relative step 0.4–2%).
  - Every sample is strictly time-ordered, uses GPS time and has no duplicate hash.
- **Width honesty.**
  - Only 42–63% of values re-render to the same 8-digit string after a float32 round-trip.
  - The rate falls with the leading digit, from 0.89 to 0.10, as expected from float32 versus decimal spacing.
  - The final digit is uniformly distributed.
  - So the source is double precision printed at 8 significant digits, not widened float32.
- **Raw rows.** The judge confirmed that column 9 is `dens_x` in the raw text. The -Infinity rows form a 50 s flagged anomaly in 2022-10.
- **Rights.** The judge fetched the homepage and README live; both state CC BY 4.0 for the density data, and the header of every file says the same.
- **Novelty.**
  - `novelty.py` `--type`, `--instrument`, `--archive` and `--terms` (thermosphere, neutral density, tudelft, GC_DNS_ACC, mass density, siemes) returned no matches locally or downstream.
  - The `--url` path crashes on an unrelated malformed URL in another recipe (a tool bug). A manual grep of `datasets/`, `staging/`, the registry and the ledger found no thermosphere.tudelft.nl recipe.
