# Hinode EIS level-0 Fe XII 195.12 Å window, raw CCD DN (int16)

**Material.** Raw counts from the Hinode EUV Imaging Spectrometer (EIS). They come from
the short-wave CCD (band B) in the spectral window around Fe XII 195.12 Å, the
strongest EIS coronal line. Each sample is one EIS level-0 study file
(`eis_l0_YYYYMMDD_HHMMSS.fits.gz`, one raster or sit-and-stare execution). It holds the
window of every exposure row in table order, shaped `[exposure][slit pixel][wavelength pixel]`
as little-endian int16. The values are native 14-bit ADC DN. The ~490–620 DN CCD
pedestal, the coronal line profile, cosmic-ray hits and 16383 saturation are all kept.
Nothing is dark-subtracted or calibrated.

**Scope.** 125 pinned files from 2007-01-18 to 2023-04-23 (54 study acronyms). Of these,
12 are dropped by the zero-dropout rule (below), leaving **113 samples from 2007-01-18 to
2022-06-23 (16 years, 50 study acronyms)**. Targets of the kept files are quiet Sun 48, active region 41,
coronal hole 13, flare 9 and other 2. Window sizes are 16–72 wavelength × 104–512 slit
pixels and 5–120 exposures per file. The download is 783,975,716 bytes. The realized
primary output is 37,774,144 values (75,548,288 bytes), with a median of 161,280 values per
sample.

**One regime.** Every file has `DATATYPE Science`, `SLIT_ID 2"`, `COMPMOD 3` (DPCM
*lossless*), `BITC_VER 7` (14-bit to 12-bit companding), no on-chip binning,
`RESCUED` not T, and exactly one `FE XII 195.xxx` window (any letter case) that is int16
without TZERO/TSCAL. Code meanings come from the Solar-B mission-wide keyword list
`SB_MW_Key13.pdf`. Lossy-DCT files (`COMPMOD 7`, the majority) are excluded, because
their JPEG quality tables vary by study and would mix compression footprints. So are the
1" slit, the 40"/266" slot images, calibration/engineering files and other line windows.
One series covers one line window, so there are no sibling clones.

## Files

| file | role |
|---|---|
| `sources.tsv` | 125 pinned objects: key, size, ETag (= MD5), SHA-1, DATE_OBS, study, window TTYPE/TDIM/offset, NAXIS1/2 |
| `select_report.json` | discovery statistics (listed, probed, qualified, reject reasons, window labels seen) |
| `discover.sh`, `scripts/discover.py` | authoring only: S3 listings + 16 KiB header range reads → selection |
| `download.sh` | fetch pinned keys (resumable curl), validate each with `scripts/check_payload.py` |
| `build.sh` | `scripts/selftest.py` (synthetic decoder tests) then `scripts/build.py` |
| `verify.sh` | `scripts/verify.py`: independent decoder (gzip + own card parser + struct), byte-compare |
| `scripts/eis_fits.py` | streaming level-0 reader shared by discover/check/build (not by verify) |

## Conversion

Each file is stream-gunzipped (CRC and single member checked). The primary header and the
BINTABLE header are parsed, and column offsets come from the TFORMs. The window's
`n = w*h` big-endian int16 values are read from each row (`row*NAXIS1 + offset`). Rows are
concatenated in table order, each in FITS order (wavelength fastest), and written as
little-endian int16. The table must fill the decompressed file exactly, with zero padding
only.

## Missing values

Level-0 writes a missing exposure or packet as 0 DN, which is below the pedestal and never
a real reading. One probe file (2010, YKK_EqCHab_01W) had an all-zero exposure row. **A file
whose window contains any 0 is dropped whole** and listed in
`filtered/<id>/ingest_stats.json`. Values < 0 or > 16383 are fatal, as is a degenerate
kept sample (median < 400, < 64 distinct values, or max ≤ median). Build and verify apply
the same rules. The first build dropped 12 of 125 files (~10%). Eleven had 1–2 all-zero
exposure rows, and `eis_l0_20180713_084927` had 7,424 zero values in partial rows. The
manifest counts (113 samples / 75,548,288 bytes) are the realized post-drop output.
Dropping whole files rather than rows keeps every sample an unaltered natural record. The
cost is that the single 2023 file is lost and 2018 keeps only 4 files.

## Rights

The rights basis is the Hinode open-data policy, as for the accepted
`nasa_heliocloud_hinode_sotsp_stokes_iquv_i16` (same LicenseRef) and
`nasa_heliocloud_iris_l1_fuv_frames_i16` recipes. The Hinode European data centre says:
*"All Hinode data became publicly available on May 27, 2007. There is no restriction on
the use of the observations, but the Hinode Team has some requests. Papers based on Hinode
data should include an appropriate acknowledgement."* It adds a courtesy request not to
conflict with protected Japanese PhD thesis topics. NAOJ's instructions concern papers only
(acknowledgement, instrument papers, thesis list) and say *"there is no way of enforcing
them"*. The files are served anonymously by NASA GSFC HelioCloud; NASA is a Hinode partner.
This is an open-data policy with requested acknowledgement, **not a named license**. Use the
Hinode acknowledgement and cite Culhane et al. 2007 (Solar Physics 243, 19).

## Novelty and breadth

There is no Hinode EIS family in `datasets/`, the registry, the ledger or the downstream
corpus (`novelty.py --terms "hinode eis" "euv imaging spectrometer"` matches only this
candidate). The nearest local material by *modality* is `nasa_heliocloud_iris_l1_fuv_frames_i16`.
That is also a raw slit-spectrograph CCD, but it covers FUV, full-detector frames, a ~100–170
DN pedestal and no companding. This recipe covers EUV, narrow single-line windows and a
~500 DN pedestal, with the 14→12-bit companding lattice. The other Hinode family (SOT-SP)
is calibrated visible-light Stokes spectra. In an authoring probe on 14 decoded windows
(prefix rows of files from 2007–2022), Strict v2 gave verdict OK: nearest fdist 0.267
(Klein side-scan sonar u16), then LCL smart meter 0.269 and Juno MWR 0.282, none a clone.
IRIS FUV was not among the 10 nearest. best_bf 2.15, top op `zl.range_pack`, production
gap −2.7%. That margin is moderate (0.27 vs the 0.15 clone threshold), not large.

## Caveats

- Exposure time, target brightness and window size vary by study. This is natural spread
  within one regime, not a mixing of regimes.
- The header `SAA` flag reads `IN` for ~85% of files in every year, which suggests a
  coarse or unreliable flag, so it is not used as a filter. Cosmic-ray hits are part of the material.
- 2022 contributes one file and 2023 none (its only pick was dropped for a dropout): few lossless 2" files qualified in the sampled days.
