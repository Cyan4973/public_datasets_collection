# MSL Curiosity ChemCam Raw LIBS Per-Shot Spectra (cl5 EDR), native 14-bit DN as uint16

These are raw laser-induced breakdown spectroscopy (LIBS) spectra measured on
Mars by ChemCam on the Curiosity rover. They come from the NASA PDS
Geosciences Node data set `MSL-M-CHEMCAM-LIBS-2-EDR-V1.0` (volume
`mslccm_0xxx`).

Each sample is the complete `CCAM_LIBS_DATA_CONTAINER` of one cl5 product,
which covers one raster point on a target. It holds one 6444-pixel raw CCD
readout per laser shot, as a row-major `[shot, 6444]` uint16 matrix. Each
readout spans three spectrometers, concatenated: UV (~240-342 nm), VIO
(~382-469 nm) and VNIR (~474-906 nm). The values are the 14-bit ADC digital
numbers (0-16383) as stored by the instrument. Bias and dark are not removed.
The only change is byte order, from MSB to little-endian.

Realized scope (build of 2026-11-29):

- 500 products pinned, 498 emitted (one sample each); 2 dropped by the
  no-plasma rule (see Quality policy). Sols 13-4817, 497 distinct sols
  (2012-08-19 to 2026-02-23)
- shots per product: 30 (469), 15 (14), 10 (7), 50 (6), 150 (2)
- 96,337,800 uint16 values, 192,675,600 bytes
- value range 320-16383; 2,190 values saturated at 16383 (fraction 2.3e-5)
- per-product mode (bias plus continuum), 50 DN bins: 300 (53), 350 (118),
  400 (32), 450 (66), 500 (119), 550 (48), 600 (38), 650 (17), 700 (6),
  750 (1)
- median per-product (max − mode) 9,305 DN
- download: 208,336,536 bytes (500 whole `.dat` files)

## Source and rights

- Volume: <https://pds-geosciences.wustl.edu/msl/msl-m-chemcam-libs-2-edr-v1/mslccm_0xxx/>
- Volume MD5 manifest: `mslccm_0xxx_260730.md5` (47,061,775 bytes, sha256
  `32c69516…5c74d`). It lists 35,367 cl5 `.dat` products in 2,944 sol
  directories.
- Rights: NASA SMD open scientific data policy
  (<https://science.nasa.gov/researchers/science-data/science-information-policy/>):
  "information produced from SMD-funded scientific research activities be made
  publicly available". This is the same basis as the accepted
  `nasa_pds_m2020_supercam_libs_mic_audio_i16`, `nasa_pds_mastcamz_raw_i16` and
  `nasa_pds_sharad_edr_raw_echo_i8` recipes. The volume has no explicit CC/PD
  licence file and no stated restriction. ChemCam was built by LANL and
  CNES/IRAP.

## Selection (`discover.sh`, metadata only)

1. Candidates are every `data/solNNNNN/cl5_*.dat` entry in the volume MD5
   manifest, sorted by sol directory and then file name (spacecraft clock).
   `collection_data_inventory.csv` is not used, because it only lists recent
   releases (cl5 SCLK 764M-827M, roughly the last ~700 sols).
2. The candidates are split into 500 equal consecutive windows of about 71
   products, which is about 6 sols each. In each window, candidates are
   range-probed in order (bytes 0-40959, which covers the attached label of
   13-14 records of 2056 bytes). The first product whose label passes
   `scripts/ccam.py:parse_label` is kept. That check requires:
   - Identity: `ODL_VERSION_ID = ODL3`, `RECORD_BYTES = 2056`, the data set ID,
     `INSTRUMENT_ID = "CHEMCAM_LIBS"` (FM), APID 140 `CcamSpectra`, and
     `PRODUCT_COMPLETION_STATUS = "COMPLETE_CHECKSUM_PASS"`.
   - Acquisition: `INSTRUMENT_MODE_ID = "SPECTRAL_DATA"`, `LASER_MODE = "YES"`,
     `DARK_SPECTRA_MODE = "NONE"`, `N_SHOTS_2_AVG = 0` (no onboard averaging),
     `N_SHOTS_2_IGNORE = 0`, `GAIN_NUMBER = 0`, `SPEC_IMAGE_TYPE = 4`.
   - Layout: `^CCAM_LIBS_TABLE = LABEL_RECORDS + 1`, a single table row, and
     exactly one `CCAM_LIBS_DATA_CONTAINER` with `REPETITIONS = N_SHOTS` and
     `BYTES = REPETITIONS × 12888`. Its `CCAM_LIBS_SPECTRUM` column must be
     `MSB_UNSIGNED_INTEGER`, `ITEMS 6444`, `ITEM_BYTES 2`. Repetitions are read
     from the label, never assumed.
3. All 500 windows resolved on their first product, with no rejections. The
   80-product pilot probe was the same: every cl5 label carried the identical
   acquisition configuration. `sources.tsv` pins the URL, size
   (`FILE_RECORDS × 2056`), the volume-manifest MD5, sol, shot count, the
   spectra data offset and the SHA-256 of the label records.

Note: the attached label begins with `ODL_VERSION_ID`, not `PDS_VERSION_ID`.
This is how MIPL-generated ChemCam EDRs are written. The detached `.lbl` holds
the same label and is not fetched.

## Homogeneity

- One instrument (ChemCam LIBS flight model) and one product class: cl5, the
  per-shot LIBS spectra from the CcamSpectra APID. Excluded: cl1 (single
  averaged/dark-like spectra), cl9 (onboard spectral statistics), cl0, cc0 and
  cr0 (state-of-health and other telemetry).
- One acquisition configuration: laser on, no dark-spectra mode, no onboard
  averaging, gain 0, the same image type. This is enforced per product. No
  passive or dark-only cl5 sequence was seen in the 580 probed labels. A
  passive sequence would fail `LASER_MODE = "YES"` or the plasma rule below.
- One record layout (6444 MSB uint16 = 3 × 2148 pixels, each spectrometer
  block including a few dark edge pixels) and one 14-bit ADC lattice.
- Shot count per product varies, from 10 to 150 (150-shot products are depth
  profiles). Each product is kept whole. The regime does not change: same
  pixels, same ADC, same bias.
- Signal level varies with target distance, composition and laser focus.
  Across the 498 kept products, max − mode runs from 672 DN to ~16k DN
  (median 9,305), and per-product modes (bias plus continuum) run from ~300
  to ~750 DN, over a hard floor of about 320 DN. Weak-plasma products (e.g. a sol-470 point with a
  median shot maximum of ~1.8k DN) stay, because they are the same
  measurement.

Quality policy (build and verify apply the same rule): a product is dropped
and listed in `build_summary.json` if any of these hold:

- its maximum is less than 500 DN above its most common value (no plasma
  emission);
- it has fewer than 64 distinct values;
- any value is above 16383.

Realized drops (2 of 500), both laser-on cl5 products in which no plasma
formed:

- `cl5_426074460edr_f0060804ccam01322m1` (sol 322, focus 6.0 m): max − mode =
  497 DN
- `cl5_483877479edr_f0470598ccam02973m1` (sol 973, focus 2.5 m): max − mode =
  493 DN

In both, the shot-averaged VIO and VNIR blocks have no line structure: the
peak is only 11-21 DN above the block median, and no pixel is more than 50 DN
above it. The UV block shows only a broad ~230 DN rise. The weakest kept
products (sol 915, max − mode 672 DN; sol 980, 839 DN) do show discrete
emission lines, 170-280 DN tall, in VIO and VNIR. So the 500 DN cut separates
"no plasma" from "weak plasma" on these data, though the margin is narrow:
493/497 dropped against 672 kept.

Nothing is clipped or patched. `build_summary.json` reports the realized
saturation fraction (values equal to 16383) and the histogram of per-product
modes (bias).

## Conversion

```
table_offset = (^CCAM_LIBS_TABLE - 1) * 2056
data_offset  = table_offset + container START_BYTE - 1
values       = REPETITIONS * 6444 big-endian uint16 at data_offset
```

The values are written as little-endian uint16 in the same order: shot-major,
pixel-minor. Output file:
`samples/<id>/chemcam_libs_cl5_shot_spectra_u16/<ordinal>_sol<sol>_<product>.bin`.
The index carries `shape = [shots, 6444]`, sol, product ID, source URL and MD5,
min, max, mode, distinct-value count, saturated-value count and SHA-256.

## Scripts

- `discover.sh`: metadata-only selection (MD5 manifest plus label range
  probes) that wrote `sources.tsv`. Not part of the download/build path.
- `download.sh`: fetches the 500 pinned `.dat` files with resumable curl
  (4 in parallel). It checks size and MD5 and rejects HTML error pages
  (the host answers bad names with HTTP 200 HTML). It then re-validates every
  label and its SHA-256 and writes `download_inventory.json`.
- `build.sh`: runs `scripts/ccam.py build`, using local files only.
- `verify.sh`: runs `scripts/verify_ccam.py`, which does not import
  `ccam.py`. It has its own ODL OBJECT/GROUP tree parser and decodes with
  `array('H')` plus `byteswap`. It re-applies the quality policy, byte-compares
  every sample, and checks the index fields and the manifest totals.

## Novelty

`novelty.py --terms chemcam LIBS breakdown` finds no recipe with ChemCam or
any LIBS spectra. The only LIBS hit is
`nasa_pds_m2020_supercam_libs_mic_audio_i16`, which is a different rover and
instrument, and a different quantity (microphone acoustic pressure, not
optical emission). The nearest 16-bit spectral families are hyperspectral
image cubes (`nasa_pds_cassini_vims_qube_i16`, staged CRISM) and OOI AC-S
absorption counts. Raw per-shot plasma-emission CCD spectra are a new
modality. `zlsim.py gate` (2026-11-29) returned verdict OK, not redundant.
The closest compression-equivalent family is BBBC039 microscopy u16 (loss
0.014), but its feature distance is 0.11, above the redundancy distance.
BATSE counts, Klein sidescan and CHARIS ICP are at distances 0.10-0.11 with
losses of 0.05-0.24.
