# TU Delft GRACE-FO (GRACE-C) accelerometer-derived thermosphere density, v02c (float64)

Thermospheric neutral mass density (kg/m3) along the GRACE-C (GRACE-FO 1) orbit
at about 490-520 km and 10 s cadence. TU Delft (Siemes, van den IJssel,
Doornbos et al.) derives it from SuperSTAR accelerometer non-gravitational
accelerations, using radiation-pressure and aerodynamic satellite models.
Version 02c is the April 2024 full-mission reprocessing with improved
accelerometer calibration; later months were appended to it. The recipe
collects **column 9 of every monthly v02c file, 2018-05 to 2026-04** (96
files), as one little-endian float64 sample per file.

- Source: http://thermosphere.tudelft.nl/data/version_02/GRACE_FO_data/
- License: CC BY 4.0. Every file header says: "Thermosphere neutral density
  and crosswind data are licensed under the Creative Commons Attribution 4.0
  International (CC BY 4.0) License." The homepage says: "Density and wind
  data for the CHAMP, GRACE, GOCE and Swarm satellites are freely available
  under Creative Commons licence CC BY 4.0". The CC BY-NC-SA 4.0 satellite
  models are not used. `License_CC_BY_4.txt` is downloaded from the data
  directory.
- Citation: Siemes et al. (2023), *New Thermosphere Neutral Mass Density and
  Crosswind Datasets from CHAMP, GRACE, and GRACE-FO*, J. Space Weather Space
  Clim., https://doi.org/10.1051/swsc/2023014

## Files

`files.tsv` pins the 96 `GC_DNS_ACC_YYYY_MM_v02c.zip` files plus the license
text, about 820 MB in total (819,609,869 bytes). For each file it records the
exact Content-Length, Last-Modified and ETag from HEAD requests made on
2026-12-20, and the sha256 of every file. The sha256 values come from
probing (2018_05, 2024_05) and from the first full fetch on 2026-12-20 (the
other 94). `scripts/check_download.py` enforces them and writes
`downloads/<id>/validation.tsv`. Each zip holds one
deflated member, `GC_DNS_ACC_YYYY_MM_v02c.txt`.

Excluded:
- the 55 v02 and 66 v02b DNS zips (superseded processing versions)
- the 50 `GC_WND_ACC` crosswind zips
- all other satellites

## Format

The header contains the license text, the column definitions and this
format string:

```
(a27,1x,f10.3,1X,f8.3,1X,f7.3,1X,f6.3,1X,f7.3,1X,e15.8,1X,e15.8,1X,f4.1,1X,f4.1)
```

Each row is exactly 112 characters:

```
2024-05-01 00:00:00.000 GPS 4xxxxx.xxx  lon  lat  lst  arglat  0.xxxxxxxxE-12  0.xxxxxxxxE-12  0.0  0.0
```

The columns are:
1. date, time and time system (all GPS for GRACE-FO), together in a27
2. altitude, longitude, latitude, local solar time, argument of latitude
3. **dens_x**, the density derived from accelerometer measurements (e15.8)
4. dens_mean, the running orbit average (a smoothing of dens_x, **not
   emitted**)
5. the density flag
6. the dens_mean flag

## Output

| series | role | content |
|---|---|---|
| `density_kg_m3_f64` | primary | column 9 as IEEE-754 float64 LE, every row in file order, one `.f64` per month |
| `density_flag_u8` | auxiliary | column 11 flag (0 nominal / 1 anomalous) as uint8, aligned 1:1 |

**Missing-value policy: keep as published.** The product has no numeric
fill sentinel. Data gaps are absent rows and stay gaps (no resampling or
filling). Flagged rows and non-positive densities are kept.

There is one exception. 12 rows carry the literal Fortran rendering of
negative infinity, `      -Infinity`, in the e15.8 density field:
5 rows on 2022-10-26 and 7 on 2022-11-22. All 12 are flagged 1.0, and their
running average is finite. These rows carry no density, so they are dropped
from both series. Build and verify both enforce this:
- the token must be exactly `-Infinity`
- the row must be flagged 1.0, otherwise the run fails
- the count is recorded per sample in the index field
  `dropped_neg_infinity_rows`

Any other non-numeric token is fatal. At solar
minimum the accelerometer noise floor gives some negative values: 2,632 in
total, in 18 of the 96 months (610 of 22,440 in 2018-05). Only 3 rows of the
realized output are flagged 1. The index counts both kinds per sample. Any malformed
row is fatal: wrong length or separator, a density that is not e15.8, NaN,
a flag other than 0.0/1.0, a row outside the file month, or a decimal that
does not round-trip.

**Width.** The values are printed with 8 significant digits and a moving
exponent, and float32 cannot represent them. In both probed files 0 values
were float32-exact. The parser checks that each double re-renders to the
identical e15.8 string. `verify.sh` requires that fewer than 1% of values per
sample are float32-exact.

## Realized output (build of 2026-12-20)

- `density_kg_m3_f64`: 96 samples, 24,846,101 values, 198,768,808 bytes.
  Samples hold 22,440 values (partial first month 2018-05) up to 267,840
  values (median 266,214.5). Values range from -3.27e-14 to 8.83e-12 kg/m3.
  At least 99.0% of each sample's values are distinct, and 0 values are
  float32-exact.
- `density_flag_u8` (auxiliary): 96 samples, 24,846,101 bytes.
- `gate.py` passes. `strict_v2.py gate` reports STRONG: the nearest neighbor
  is `ecosis_cabo_leaf_reflectance_transmittance_f64` at fdist 0.072, but
  with d_bf 0.49 and c_top3 0.57. best_bf is 2.34 (`zl.delta_int`), and the
  production gap is -29%.

## Scripts

- `download.sh` does the following:
  - a one-byte liveness GET
  - a resumable `curl -C -` per file into `.part`, with stall-based
    `--speed-limit` and exact size checks
  - `scripts/check_download.py`: sha256 when pinned, zip member and CRC,
    the license, column-9 and format-string header lines, and a
    fixed-format parse of the first and last 1,000 rows
- `build.sh` runs `scripts/build.py`. It uses the fixed-column parser in
  `scripts/gfo_dns.py` (density = chars [71:86], flag = [103:107]) and
  writes the samples plus `index/<id>/samples.jsonl`. Extra index fields:
  month, time system, first/last time, min/max, distinct count, non-positive
  count, flagged count, float32-exact count and sha256.
- `verify.sh` runs `scripts/verify.py`. It is independent of the build
  parser:
  - it splits each row on whitespace into 12 tokens
  - it converts the density with exact `Fraction` arithmetic and compares
    the result byte-for-byte to the stored samples
  - it checks the index fields, the manifest totals, the floors,
    non-degeneracy (non-constant, at least 50% distinct values), width
    honesty and duplicate samples

Self-tests run in `/tmp`:
- 200k random e15.8 strings round-trip through both parsers
- synthetic malformed rows are rejected
- the two probed real files go through download-check, build and verify
  end to end

## Novelty and risks

- No thermosphere density family exists locally. The closest GRACE-FO
  recipe is `gracefo_l1b_ach1b_transplant_accelerometer_f64`, which holds raw
  L1B linear accelerations in m/s2. That is a different quantity from a
  different product: this density comes from a full aerodynamic inversion.
- Strict v2: the authoring phase expected a WEAK risk against other smooth
  8-digit decimal float64 sensor families. The realized run came back STRONG
  with no clone. This is a float64 series parsed from scientific-notation
  decimals with a moving exponent, and it carries ~94 min orbital modulation
  and storm-time excursions spanning several orders of magnitude. No other
  products are mixed in.
