# MSL ChemCam LIBS cleaned, calibrated per-shot spectra (CCS), float64

`pds_msl_chemcam_libs_ccs_calibrated_spectra_f64` collects 200 ChemCam
laser-induced breakdown spectroscopy **CCS** products from the Curiosity rover
(PDS3 data set `MSL-M-CHEMCAM-LIBS-4/5-RDR-V1.0`, volume `mslccm_1xxx`,
`PRODUCT_TYPE = "CHEMCAM-CCS"`). Each sample is one observation point (one
raster point on a Martian rock or soil): the calibrated spectrum of every
laser shot, `[shot, 6144 channels]`, shot-major, little-endian IEEE float64.

| | |
|---|---|
| Series | `chemcam_ccs_shot_spectra_f64` (single primary series) |
| Samples | 200 observation points, sols 1425-4954 |
| Shots per sample | 194 x 30, 3 x 50, 2 x 15, 1 x 10 (6,010 shots) |
| Values | 6,010 x 6,144 = 36,925,440 float64 |
| Primary bytes | 295,403,520 |
| Download | 602,210,261 bytes (200 CSV files) + DataCite JSON |

## Source and license

- Volume: <https://pds-geosciences.wustl.edu/msl/msl-m-chemcam-libs-4_5-rdr-v1/mslccm_1xxx/>,
  MD5 manifest `mslccm_1xxx_261207.md5` (66,899,587 bytes, sha256
  `0aea7b58...c0ec`), 31,838 `cl5_*ccs_*p3.csv` products.
- License: **CC0-1.0**. DataCite record
  [10.17189/1519485](https://doi.org/10.17189/1519485) ("MSL MARS CHEMCAM
  LIBS SPECTRA 4/5 RDR V1.0", alternate identifier
  `MSL-M-CHEMCAM-LIBS-4/5-RDR-V1.0`) lists "Creative Commons Zero v1.0
  Universal" (`cc0-1.0`) and the U.S. Government work statement.
  `download.sh` fetches it and fails unless both the identifier and
  `cc0-1.0` are present. The NASA Science Data license page
  (<https://science.data.nasa.gov/about/license>) says NASA-led mission data
  "are licensed as Creative Commons Zero" unless marked otherwise; the CCS
  files carry no restrictive notice.

## What CCS is, and how it differs from the accepted EDR recipe

The accepted `nasa_pds_msl_chemcam_libs_edr_spectra_u16` collects **raw**
cl5 EDR products (volume `mslccm_0xxx`, data set `...-2-EDR-V1.0`): 6,444
CCD pixels per shot as 14-bit ADC digital numbers (uint16), with bias and
dark still in, and no wavelength or response calibration.

CCS is a separately archived level-4/5 RDR product. The ChemCam team's CCOPS
pipeline writes it from the EDR shots and the matching dark (cl9) product. It
holds a different physical quantity:
dark subtraction, wavelet denoising (`DNOISEITER 10`, `DNOISESIG 3`),
continuum removal (`CONTINUUM*` parameters), wavelength calibration onto a
fixed 6,144-channel grid (6,444 raw pixels become 3 x 2,048 channels), and
instrument-response correction to radiance (`UNIT = RADIANCE` in the label).
Values span about 1e8 to 1e13 with sharp emission lines, and include about
1.2% exact zeros and 1-2% small negatives left by continuum removal and
denoising. The CCS bytes are not a widened copy of the EDR DN.

Discovery also skips any CCS point whose SCLK is in the EDR recipe's 500-product
selection (3 skips), so the two recipes never hold the same laser shots.

Not selected: the non-calibrated `cl5_*rdr_*.csv` products of the same
volume (the scout measured fdist 0.076 to an existing float64 family for them),
passive (`psv`) and RMI (`prc`) products. The `median` and `mean` columns of
the CCS are derived from the shots and are dropped, as is the wavelength
column (identical in every file).

## Homogeneity

- One processing generation: **CCOPS 3.1 only**. A 601-header survey over
  the whole volume found clean, sol-ordered version boundaries: 2.0 from sol
  13, 2.1 from sol 183, 3.0 from sol 502, 3.1 from sol 1421. This matches
  errata release 18, in which CCS from sol 1418 on were reprocessed with a
  new wavelength calibration. Candidates are therefore restricted to
  sol >= 1418, and every file must also declare `SOFTWARE_VERSION_ID = 3.1`.
  All 630 headers probed in the 3.1 range were version 3.1.
- Identical processing parameters in every probed header (CONTINUUMUVMIN 6,
  CONTINUUMVISMIN 6, CONTINUUMVNIREND 3, CONTINUUMVNIRMIN 5, DNOISEITER 10,
  DNOISESIG 3, MATCHEDFILTER 2); they are enforced per file.
- One wavelength grid: all 6,144 wavelength strings must hash to the pinned
  sha256 `3e509122...74c6` (240.81100 to 905.57349 nm). Deviating files are
  rejected, never mixed in.
- Mars targets only. Calibration-target observations (`TARGET` "Cal Target
  N" / "CCCT", or `DISTT` < 1,700 mm; the onboard calibration holder is at
  about 1,590 mm) are excluded. 6 were rejected during discovery.
- One component per series: per-shot calibrated intensity. There are no
  sibling series.
- NSHOTS policy: natural per-point samples, kept whole. The shot count is
  whatever the team commanded (30 is standard, and 10, 15 or 50 occur). No
  point is split or concatenated. Every sample has at least 61,440 values.

## Why float64 is the honest width

The label declares each shot field as `ASCII_REAL` and prints it with 8
significant digits (`3.7118238e+11`). float32 carries about 7.2 digits.
Re-encoding the published decimals through float32 and printing them back
at 8 digits reproduces only about 45% of them (0.443-0.464 over 8 probe
files, 0.453 in the 5-file self-test of this recipe). A float32 source
printed the same way gives 100% (simulated on the same values). So float32
would lose information, and float64 is the narrowest IEEE type that stores
every published value exactly. `verify.sh` recomputes this share on every
build and fails if it exceeds 80%.

## Breadth (Strict v2)

`zlsim.py gate` on the built 200-sample output: verdict **OK**, not
redundant. own best_bf 2.046 (top op `zl.tokenize_numeric_sorted`),
production geomean 1.902, gap -7.04%, which is a real weakness of the
production model on this material. Nearest family:
`local:geonames_postal_fixed:geonames_postal_longitude_f64`. Its fdist of
0.1492 is just under the 0.15 threshold, so that one clone condition holds.
The compression conditions clearly fail: d_bf 0.677 against a 0.05
threshold (best_bf 4.03 against 2.05) and c_top3 0.775 against 0.10. Next:
`tr_train:geo_point_coordinates_f64` at fdist 0.174 (d_bf 0.035, but
c_top3 0.33). All other neighbours have fdist > 0.18. The earlier author
probe on 8 mixed-CCOPS files gave fdist 0.1503 to the same neighbour. The
feature distance is borderline. The compression behaviour is not.

## Selection (discover.sh, metadata only)

1. Fetch the volume MD5 manifest. Candidates are every
   `data/solNNNNN/cl5_*ccs_*p3.csv` with sol >= 1418 (22,658), sorted by
   (sol, name).
2. Split them into 200 equal windows. In each window, range-probe the first
   24 KB of candidates, starting at the window middle and wrapping, and skip
   SCLKs held by the EDR recipe. Keep the first product whose header passes
   `scripts/ccs.py policy_reason`.
3. Pin URL, size (from HTTP Content-Range), volume MD5, NSHOTS, CCOPS
   version, TARGET and DISTT in `sources.tsv` (sha256 `7b41064d...afce`).

## Conversion

Skip the 17 `#` rows (their trailing `, , ,` padding is checked against the
column count). Split each of the 6,144 CRLF data rows on `,` and parse
fields 1..N with Python `float()`, which rounds decimals correctly to
binary64. Write them shot-major as `<f8`. `-0.0000000` stays negative zero.
There are no fill values. Any malformed field, row, header or grid is fatal,
and nothing is patched or dropped.

Output:
`samples/pds_msl_chemcam_libs_ccs_calibrated_spectra_f64/chemcam_ccs_shot_spectra_f64/<ordinal>_<product>.bin`,
plus `index/.../samples.jsonl`. Each index row has the standard fields plus
shape, sol, target, DISTT, CCOPS version, min, max, distinct count and
sha256.

## Scripts

- `discover.sh` documents how `sources.tsv` was produced (not run by the
  pipeline).
- `download.sh` validates the plan, checks the DataCite rights record, then
  fetches with curl (resumable, 4 in parallel). It checks size and MD5 and
  fully parses every CSV against the header policy, then writes
  `download_inventory.json`.
- `build.sh` (`scripts/ccs.py`) uses local files only and emits the samples,
  index and `filtered/.../build_summary.json`.
- `verify.sh` (`scripts/verify_ccs.py`, no shared code with build) re-parses
  each CSV with the csv module, re-derives the bytes with `struct`, and
  byte-compares them. It also checks the index, MD5, non-degeneracy (at
  least 1,000 and at least 25% distinct values, at most 50% zeros), the
  float32 honesty bound, manifest totals and floors.

## Caveats

- CCS is processed from the same instrument and shots as the EDR family.
  The quantity, grid, width and value statistics differ, but the scene
  content (Martian LIBS emission lines) is related.
- About 4% of samples have a non-standard shot count, so sample sizes vary
  (61,440 to 307,200 values).
- Sols 13-1417 (CCOPS 2.x/3.0) are deliberately out of scope.
