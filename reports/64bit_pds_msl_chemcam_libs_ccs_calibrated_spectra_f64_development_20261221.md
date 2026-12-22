# MSL ChemCam LIBS CCS calibrated per-shot spectra float64 development

## Outcome

Accepted `pds_msl_chemcam_libs_ccs_calibrated_spectra_f64` from the official PDS3 archive volume `mslccm_1xxx` of data set `MSL-M-CHEMCAM-LIBS-4/5-RDR-V1.0` (PDS Geosciences Node).

This family is separate from the accepted `nasa_pds_msl_chemcam_libs_edr_spectra_u16` recipe:

- **EDR recipe:** raw 14-bit CCD digital numbers, 6,444 pixels per shot, with bias and dark still in. Volume `mslccm_0xxx`, data set `...-2-EDR-V1.0`.
- **This recipe:** the ChemCam team's level-4/5 CCS product. CCOPS 3.1 applies dark subtraction, wavelet denoising, continuum removal and wavelength calibration onto a fixed 6,144-channel grid, then instrument-response correction to radiance. The archive publishes the result as 8-significant-digit ASCII reals.
- **No shared shots:** discovery skipped the 3 observation points whose SCLK is in the EDR recipe's selection.

## Source and rights

- **Source:** `https://pds-geosciences.wustl.edu/msl/msl-m-chemcam-libs-4_5-rdr-v1/mslccm_1xxx/data/solNNNNN/cl5_*ccs_*p3.csv`
- **Volume MD5 manifest:** `mslccm_1xxx_261207.md5` (66,899,587 bytes, sha256 `0aea7b58…c0ec`). It lists 31,838 CCS products; 22,658 of them are at sol ≥ 1418.
- **Selection:** pinned in `sources.tsv` (sha256 `7b41064d3fa5462961a61d28c80101df681e9d4039cfa5f3c4bc353b5ec2afce`). It covers 200 CSV files, 602,210,261 bytes. Each file is checked for size and volume MD5 and fully parsed.
- **License:** CC0-1.0.
  - DataCite record 10.17189/1519485 has alternate identifier `MSL-M-CHEMCAM-LIBS-4/5-RDR-V1.0` and rightsList "Creative Commons Zero v1.0 Universal" (`cc0-1.0`), plus the U.S. Government work statement. download.sh re-checks it on every run.
  - The NASA Science Data license page licenses NASA-led mission data as CC0 unless the file is marked otherwise.
  - The CCS files carry no restrictive notice.

## Shape and conversion

Each natural record is one CCS product, which is one ChemCam observation point. The file has 17 `#` keyword rows, then 6,144 rows of `wave, shot1..shotN, median, mean`.

A sample is the `shot1..shotN` columns written shot-major as a `[NSHOTS, 6144]` little-endian float64 matrix:

- Each value is converted with Python `float()`, a correctly rounded decimal-to-binary64 conversion.
- The wavelength column is dropped (identical in every file), and so are the derived median and mean columns.
- There is no fill value. Zeros, negatives and `-0.0` are kept as published.
- Points are never split or concatenated.

Homogeneity pins:

- **Processing:** CCOPS 3.1 only (sol ≥ 1418, the errata release 18 reprocessing boundary), with identical processing parameters in every file: CONTINUUM* 6/6/3/5, DNOISEITER 10, DNOISESIG 3, MATCHEDFILTER 2.
- **Grid:** one 6,144-channel grid, pinned by the sha256 `3e509122…74c6` of the grid strings (240.811–905.573 nm).
- **Targets:** Mars targets only. TARGET must not be Cal Target or CCCT, and DISTT must be ≥ 1,700 mm; the selected points range from 1,923 to 4,515 mm.

float64 is the honest width. Re-encoding the published decimals through float32 reproduces only 46.1% of them (976,763 values tested). A float32 source printed at 8 digits would reproduce 100%.

## Accepted output

- **Primary series:** `chemcam_ccs_shot_spectra_f64` (single series)
- **Samples:** 200 observation points, 200 distinct sols (1425–4954) and 200 distinct targets
- **Shots per sample:** 194 × 30, 3 × 50, 2 × 15, 1 × 10 (6,010 shots)
- **Primary values:** 36,925,440
- **Primary bytes:** 295,403,520
- **Sample sizes:** minimum 61,440 values, median 184,320, maximum 307,200
- **Value range:** −4.07e11 to 1.91e13
- **Zeros:** 1.18%. They are always the CCOPS edge-masked VNIR channels 4096–4107 and 6084–6143.
- **Negatives:** 1.71%
- **Distinct values:** at least 98.7% in each sample
- **Strict v2:** OK
  - Own best_bf is 2.046 (top op `zl.tokenize_numeric_sorted`), and the production gap is −7.04%.
  - The nearest neighbour is `geonames_postal_longitude_f64`. Its fdist of 0.1492 is under the threshold, but d_bf is 0.677 and c_top3 is 0.775, so it is not a clone.
  - The next neighbour, `geo_point_coordinates_f64`, has fdist 0.174 and c_top3 0.33.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I ran it myself and got VERIFY OK. Its independent parser byte-compares all 200 samples and reports f32 reprint share 0.4611.
- **Bytes:** I decoded 10 samples with `struct`, covering sols 1425–4954 and all NSHOTS variants.
  - Magnitudes fall in physically consistent bands.
  - No shot is duplicated within a sample; shot-to-shot relative L1 is 0.05–0.6.
  - Every value is exactly an 8-significant-digit decimal.
  - The zeros sit at the same 72 masked channels in every sample.
- **Conversion:** I checked sample bytes against the CSVs with my own parser on three files (50, 10 and 30 shots): exact match, and the median/mean columns are excluded. Values in [1e7, 1e8) are printed without an exponent but keep 8 significant digits. My float32 reprint shares were 0.460–0.473.
- **Reproducibility:** build.sh reads local files only. There are no credentials in any script.
- **Rights:** I read the downloaded DataCite JSON (cc0-1.0 for this exact data set ID) and fetched the NASA license page.
- **Novelty:** the source path `mslccm_1xxx` is in no accepted recipe.
  - `novelty.py --terms` finds only the 16-bit EDR family locally and downstream.
  - `novelty.py --url` crashed on an unrelated malformed corpus URL ("Invalid IPv6 URL"), so I grepped `datasets/` and `staging/` for the host path by hand.
  - The breadth keys match only the 16-bit EDR family (same measurement type).
- **Errata:** release 18 reprocessed CCS from sol 1418 with a new wavelength calibration, which confirms the generation boundary the recipe uses.
- **Caveats:**
  - CCS and EDR come from the same instrument and modality, so novelty is labelled `new_quantity`, not new modality.
  - The fdist margin to geonames longitude is thin. Non-clone status rests on the large compression differences.
