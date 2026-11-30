# NOAA-20 CrIS FSR SDR calibrated infrared radiance spectra (float32)

Calibrated Earth-scene spectral radiance from the Cross-track Infrared Sounder
(CrIS) on NOAA-20 (JPSS-1). CrIS is a Fourier-transform interferometer. The
IDPS operational Full-Spectral-Resolution SDR product (`CrIS-FS-SDR`, files
`SCRIF_j01_*_oeac_ops.h5`) stores one 32-second granule per file: 4 scans x
30 fields of regard x 9 fields of view, each with a complete apodization-free
spectrum in three bands:

| series | HDF5 field | channels | range (40 granules) | values / granule |
|---|---|---|---|---|
| `cris_n20_fsr_es_real_lw_radiance_f32` | `/All_Data/CrIS-FS-SDR_All/ES_RealLW` | 717 (650-1095 cm^-1) | 5.46 .. 196.9 | 774,360 |
| `cris_n20_fsr_es_real_mw_radiance_f32` | `/All_Data/CrIS-FS-SDR_All/ES_RealMW` | 869 (1210-1750 cm^-1) | -0.19 .. 103.6 | 938,520 |
| `cris_n20_fsr_es_real_sw_radiance_f32` | `/All_Data/CrIS-FS-SDR_All/ES_RealSW` | 637 (2155-2550 cm^-1) | -0.045 .. 11.04 | 687,960 |

The unit is mW/(m^2 sr cm^-1) throughout. The bands differ by about 200x in
magnitude, so each band is its own series and they are never pooled.

## Source and license

- Bucket: `https://noaa-nesdis-n20-pds.s3.amazonaws.com/CrIS-FS-SDR/2025/06/01/`
  (NOAA Open Data Dissemination, anonymous HTTPS).
- License: the AWS Open Data registry entry `noaa-jpss.yaml` lists
  `CrIS-FS-SDR` and the bucket ARN, and says: "NOAA data disseminated through
  NODD are open to the public and can be used as desired." NOAA asks for
  attribution and forbids implying endorsement. `download.sh` re-checks
  this text on every run.

## Scope

The scope is 40 granules from the UTC day 2025-06-01. The selection rule is
in `discover.sh`: sort the day's 2,700 keys and keep index `33 + 67*i`. That
gives one granule about every 35.7 minutes. Because the orbit takes about
101 minutes, the picks cover ascending (day) and descending (night) passes at
all latitudes; near the solstice that includes Arctic polar day and Antarctic
polar night. The keys, sizes, MD5s (taken from the S3 ETags) and SHA-256 values (from
the first full download, 2026-11-29) are pinned in `granules.tsv`.

- Download: 636,467,204 bytes, including the imaginary spectra, NEdN and QF
  arrays that are not kept.
- Primary output: 120 samples (40 per band), 384,134,400 bytes and
  96,033,600 float32 values.

## Pipeline

- `download.sh` checks the license YAML. It then fetches each pinned granule
  with resumable curl and validates it with `scripts/cris_sdr.py
  check-granule`: size, MD5, the HDF5 user-block identity (J01 / CrIS /
  CrIS-FS-SDR / ops / SDR, with date and start time equal to the file name),
  SHA-256, and a full decode of the three bands. The observed SHA-256 values
  are also written to `downloads/<id>/observed_sha256.tsv`.
- `build.sh` runs the synthetic self-test, then
  `scripts/cris_sdr.py build`. The HDF5 reader is `scripts/h5v1.py`, written
  in pure stdlib and limited to superblock v0 behind the 1024-byte user block,
  v1 object headers, symbol-table groups and v1 chunk B-trees. Each `ES_Real*`
  dataset must be one chunk with the filter pipeline exactly
  [shuffle(4), deflate(5)] that inflates to exactly 4*30*9*nchan*4 bytes. After
  un-shuffling, the stored float32 words are written unchanged, one file per
  granule and band.
- `verify.sh` runs the self-test, then decodes again by a second path: its
  own chunk walk, `zlib.decompress`, a different un-shuffle routine, and
  classification with `struct`. It byte-compares every sample, re-checks the
  index fields and the dropped-granule set, and checks that `sample_count` and
  `total_size_bytes` in the manifest match the output.

## Missing values

IDPS float32 fill sentinels (any value <= -999.0, such as -999.3, -999.5 or
-999.8) are kept in place and counted per sample (`fill_count`). If any band
of a granule is more than 50% fill, or has fewer than 1,000 distinct valid
values, the build drops all three bands of that granule. NaN, Inf, or any
non-sentinel value outside [-100, 500] is fatal. In the realized build all 40
granules had zero fill values in all three bands, so no granule was dropped.

## Excluded

- From each file: `ES_Imaginary*`, `ES_NEdN*`, the QF/DS/ICT arrays, the
  laser wavelengths, the fringe counts and the product attributes.
- The separate geolocation product (GCRSO), which is never downloaded.
- Other days, satellites (S-NPP, NOAA-21) and product suffixes.
