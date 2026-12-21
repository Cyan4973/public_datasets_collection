# SDO/EVE ESP CH_30 He II 30.4 nm irradiance float32: development report

## Outcome

`sdo_eve_esp_l1_ch30_heii_irradiance_f32` is accepted. It is the first solar extreme-ultraviolet (EUV) irradiance time series in the corpus. Each sample is the native float32 CH_30 band (27.16-33.8 nm, dominated by He II 30.4 nm) of the EUV SpectroPhotometer (ESP) on NASA's Solar Dynamics Observatory, at 0.25 s cadence, taken from the LASP Level 1 version 008 product.

The nearest accepted solar family is `noaa_goes16_xrs_1s_flux_f32`. That family is soft X-ray (0.1-0.8 nm) from a different instrument at 1 s cadence. Strict v2 did not place the two near each other.

## Source and rights

- **Source:** LASP SDO/EVE SPOC archive, `https://lasp.colorado.edu/eve/data_access/eve_data/products/level1/esp/{YYYY}/esp_L1_{YYYYDDD}_008.fit.gz`. Anonymous HTTPS directory listings.
- **Selection:** the 15th of every month from 2010-05 to 2026-11, 199 files. The rule is resolved by `discover.sh`. One substitution: 2022-09-15 → 2022-09-14, because `esp_L1_2022258_008` is a leftover of the older product generation (128-byte rows, EXTNAME `ESP`).
- **Pins:** files.tsv records the size and Last-Modified of every file, and SHA-256 for 3 probe files.
- **Downloaded bytes:** 2,001,338,826.
- **License:** CC0 1.0 under the NASA Science Data license: "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission ... are licensed as Creative Commons Zero. There are no restrictions on the usage of these data." The FITS headers carry no restrictive notice; they state "SDO Mission scientific and model results are open to all." and ask for acknowledgement and version numbers. This is the same NASA CC0 basis as the accepted SDO HMI/AIA recipes.
- **Citation:** "Courtesy of NASA/SDO and the EVE science team"; Didkovsky et al. 2012, doi:10.1007/s11207-009-9485-8; product version 008.

## Shape and conversion

**Natural record.** One UTC-day gzip FITS file: an empty primary HDU plus one BINTABLE `ESP_L1` with 126-byte rows and 32 columns. One sample is the full CH_30 column of that day, in row (time) order.

**Decoding.**
- A pure-stdlib reader parses the 2880-byte header blocks.
- The CH_30 offset (byte 28) is derived from the TFORM list.
- The reader asserts the header identity (ESP_L1, EVE_ESP, VERSION 008, CADENCE 0.25, TTYPE8 CH_30, TFORM8 E, TUNIT8 W m^-2), the file length and zero padding, YEAR/DOY equal to the file date, and strictly increasing TAI_SECONDS.
- Big-endian float32 cells are byte-swapped to little-endian. The bit patterns are unchanged, with no scaling, masking or interpolation.

**Missing values.**
- The product fill value -1.0 (0xBF800000) is kept in place. It coincides exactly with rows that carry a critical L1C flag: eclipse, not-primary-filter, off-point, invalid transfer.
- Time gaps are not padded.
- Day policy, applied by build and re-derived by verify: drop a day with more than 20% fill or non-finite rows, fewer than 1,000 rows, or fewer than 100 distinct valid values.
- Seven days are dropped, with 20.8-31.8% fill: 2010-07-15, 2014-01-15, 2015-04-15, 2020-01-15, 2025-01-15, 2025-10-15 and 2026-07-15. 2014-01-15, for example, is an off-point calibration manoeuvre.

**Excluded.** CH_18, CH_26 and CH_36, the quad diode, the dark diode, precision and efficiency columns, flags, and time columns. The sibling bands come from the same file.

## Accepted output

- Inventory days: 199; kept: 192; dropped by the day policy: 7
- Primary samples: 192 (`samples/<id>/eve_esp_ch30_heii_irradiance_f32/YYYYMMDD.f32`)
- Primary values: 66,139,593
- Primary bytes: 264,558,372
- Sample size: minimum 199,123 values (2026-11-15, 2026 dropouts), median 345,599, maximum 345,600
- Fill: 567,132 values (0.86%), at most 6.94% on any day; no NaN or Inf
- Distinct valid values per day: 16,122-71,449; xz ratio about 5.25 (2018-12-15)
- Aggregate decoded SHA-256 (index order): `a19f32af214635eda0470ff817567dac438f9c74266d0bc2b9a680086938f540`
- Strict v2: **STRONG**. best_bf 7.81 (zl.delta_int), Transformer gap -43.4%, nearest `tr_train:localized_narratives_trace_f32` at fdist 0.352. No redundant series, sibling clones or fill warnings.

**Known native quirk.** 1,144 rows (19 on 2021-12-15, 1,125 on 2023-02-15) are non-primary-filter rows that the product left unflagged. They carry constant negative dark-subtracted values (about -3.7e-4 and -4.5e-4). They are preserved as stored, at 0.0017% of values. The manifest's missing-value text does not mention them; it would be worth adding a line at promotion time.

## Judge checks

- **Gate:** ran `tools/autocollect/gate.py staging/<id>` myself. PASS, no warnings.
- **verify.sh:** ran it myself. The selftest passed, then `verify ok: kept=192 dropped=7 values=66139593 bytes=264558372 median=345599`.
- **Build locality:** build.sh reads only `.data/downloads/<id>/daily/`. The 199 files sum to exactly 2,001,338,826 bytes, matching files.tsv. No network code in build, verify or the selftest.
- **Independent decode:** decoded `esp_L1_2018135_008` with the whole-row struct format `>20fhfhidffffBBd`. CH_30 is byte-identical to `20180515.f32`.
- **Byte inspection:** inspected 8 samples from 2010 to 2026 (`struct`).
  - Values 4.6e-4 to 1.11e-3 W m^-2; exponent byte 115-117; all 256 low-byte values occur.
  - Values lie on a count step times a drifting gain. The width is honest: native TFORM E, not a widened integer, and float16 round-trip is near zero.
  - No duplicate samples by SHA.
- **Fill vs flags:** cross-tabulated fill against FILTER, L1C_FLAGS and L1NC_FLAGS on 2011-03-15, 2014-03-15 and 2014-01-15. Fill equals exactly the critical-flagged rows.
- **Negative values:** investigated the two days with negative minima. They are unflagged non-primary-filter rows with dark diode CH_D = 0, a native product quirk.
- **Interleave warning (lag 6, ratio 0.4976):** a false positive. strict_v2 takes the median |diff|; on lattice data over the even-length lag-6 list, that median averages a 0-step and a 1-step diff. My mean-|diff| profile is flat (about 0.85 of lag 1 for lags 2-12), and the residual autocorrelation shows only an instrumental lag-1 value of -0.2 to -0.3. The series is a single scalar FITS column.
- **Rights:** opened science.data.nasa.gov/about/license and dumped the FITS header myself. CC0 applies and there is no restrictive notice. A grep of all scripts and the manifest found no credential patterns.
- **Novelty:**
  - novelty.py (run through a /tmp wrapper; the stock script crashes on a malformed corpus URL) found only self-matches for the URL and terms.
  - `--type solar_euv_irradiance --instrument 'SDO/EVE ESP' --archive lasp.colorado.edu/eve` returned 0 matches in each category.
  - In the vocabulary, the nearest types are solar_xray_irradiance (GOES XRS) and stellar_light_curve (TESS).
  - Labelled `new_source`: a new instrument and archive with a new EUV band, inside the existing solar-irradiance time-series modality.
