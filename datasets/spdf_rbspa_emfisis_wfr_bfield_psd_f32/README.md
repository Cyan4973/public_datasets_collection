# Van Allen Probe A EMFISIS WFR L2 Search-Coil Magnetic Wave PSD (BuBu/BvBv/BwBw) Float32

Native IEEE-754 float32 **magnetic-field wave power spectral density**
(nT^2/Hz), measured by the EMFISIS search-coil magnetometer on Van Allen
Probe A (RBSP-A). The Waveform Receiver (WFR) produces one spectral matrix
every 6 s in survey mode, over 65 quasi-logarithmic frequency channels from
2.14 Hz to 11.24 kHz. This recipe takes the three magnetic diagonal terms of
the Level-2 product. `BuBu`, `BvBv` and `BwBw` are the auto-spectra of the
search coil's U, V and W axes in the science UVW frame. The spectra show
whistler-mode chorus and hiss, magnetosonic waves and the low-frequency
background along the probe's ~9 h elliptical orbit (600 km x 5.8 Re).

One sample is one UTC day and one axis: the day's valid 6 s records x 65 bins.

## Source

- Bucket: NASA GSFC HelioCloud,
  `https://gov-nasa-hdrl-data1.s3.amazonaws.com/spdf/cdaweb/data/rbsp/rbspa/l2/emfisis/wfr/spectral-matrix-diagonal/YYYY/rbsp-a_wfr-spectral-matrix-diagonal_emfisis-l2_YYYYMMDD_vX.Y.Z.cdf`.
  This is the SPDF/CDAWeb mirror, read with anonymous HTTPS. It is not
  requester-pays.
- The prefix holds 2,599 daily files, one per day from 2012-08-30 to
  2019-10-14. They average 17.5 MB. The file version follows the processing
  epoch: v1.2.x/v1.3.x through 2014, v1.4.x and v1.5.x in 2015, and v1.6.x
  from 2015-09-29. 429 file names carry exactly **v1.6.4** (2015-10-01 to
  2019-10-12). The file-name version is not the whole story: the in-file
  `Data_version` attribute of the v1.6.4-named files dated 2015-10..2016-03
  is '1.1.3' and they have no `Software_used`, which points to an older
  processing chain, and a handful carry '1.6.2', '1.6.3', '1.6.5' or
  '1.6.7'. ETags are either single-part MD5 or multipart over 8 MiB parts;
  the part size was confirmed with `HEAD ?partNumber=N`.
- File layout, checked per file: uncompressed CDF v3.6, data encoding **1
  (NETWORK, big-endian)**, row-major. `BuBu`/`BvBv`/`BwBw` are
  `CDF_REAL4 [65]`, record-varying and GZIP-compressed (about 57 CVVRs per
  variable). Each has one record per `Epoch` (TT2000), usually 14,400
  records per day. `FILLVAL` is -1e31, `VALIDMIN` 1e-30 and `UNITS` nT^2/Hz.
  `WFR_frequencies` is one non-varying 65-value grid.

## Rights

- NASA Science Data license page
  (<https://science.data.nasa.gov/about/license>, re-fetched and checked by
  `download.sh`): "Unless the data file is marked with a restrictive notice
  or license, data that is provided from a NASA-led mission including
  observations, engineering, calibration, and auxiliary data are licensed as
  Creative Commons Zero. There are no restrictions on the usage of these
  data." The Van Allen Probes are a NASA Living With a Star mission.
- The parent product DOI **10.48322/be1v-n754** ("Van Allen Probe A EMFISIS
  Waveform Receiver (WFR) Cross Spectral Matrix, Level 2 (L2), 6 s Data") has
  DataCite `rightsIdentifier = cc0-1.0`. `download.sh` re-fetches and checks
  it. The narrower DisplayData DOI 10.48322/ht08-hj48 ("WFR diagonal
  components") has an empty rightsList, so the recipe relies on the NASA page
  plus the parent DOI.
- Caveat: the in-file `Rules_of_use` points to
  <http://emfisis.physics.uiowa.edu/data/use_policy>, read on 2026-11-30. That
  page is a publication-courtesy guideline "expected" of "a fair and honorable
  member of the RBSP community". It asks users to notify the PI, invite the PI
  as co-author and circulate drafts. It names no license and no usage
  restriction. The recipe treats it as an attribution and collaboration
  request, not as a restrictive notice that would displace NASA's CC0
  default. The accepted REPT recipe reads its own `Rules_of_use` pointer the
  same way.

## Selection

`discover.sh` lists the eight year prefixes (metadata only, run 2026-11-30).
It keeps files named v1.6.4 that are 15-20 MB, which means complete survey
days; this excludes short partial days and the rare double-size files. That
leaves 426 days. It then reads the first 64 KiB of each (range GET; the CDF
header and the global-attribute chain, which ends before about 47 KB) and
keeps only files whose in-file `Data_version` is '1.6.4' and whose
`Software_used` is 'wfr_spectra_calibrator.pro, version1.2.1'. Of the 426,
350 pass; 71 are '1.1.3' with no calibrator tag (2015-10..2016-03) and 5
are other 1.6.x. For each of 40 dates spaced evenly over the eligible span
2016-03-23..2019-10-12, it takes the nearest unused eligible day. The result
runs from **2016-04-12 to 2019-09-25**, about one day every 5 weeks: 9 days
in 2016, 11 in 2017, 12 in 2018 and 8 in 2019. That spans about two cycles of the
orbit's local-time precession. `sources.tsv` pins each key's size, ETag and
LastModified, and its SHA-256 is enforced. The download is **692,428,979
bytes**.

The first pinned set, from file names alone, failed in `download.sh` on its
first day (2015-10-19, in-file Data_version '1.1.3'). The per-file check
worked as intended; the selection was then tightened as described above.

**Deviation from the screener note.** The screener asked for one product
version, naming v1.4.3, *and* for days spread over 2013-2019. Those two asks
conflict: v1.4.3 exists for only 26 days, 2014-12-25..2015-06-21. The recipe
keeps the one-exact-version rule and uses v1.6.4, the most common single
version, which covers about 3.5 years once the in-file version is
required as well. As a result 2013-2015 are not represented. Headers of v1.3.6, v1.4.3 and v1.6.5 files were compared
during authoring. They have the same variables, types, dims, UNITS,
FILLVAL/VALIDMIN and calibrator (`wfr_spectra_calibrator.pro`); v1.6.x adds
flag variables and richer descriptions. Adding older days would therefore
probably be safe, but it is not done.

## What is emitted

Three primary series, `bubu_f32`, `bvbv_f32` and `bwbw_f32`. Each has one
sample per kept day, `samples/<id>/<series>/<YYYYMMDD>.f32`, with shape
`kept_records x 65` in row-major order (frequency fastest), as raw
little-endian float32.

**Conversion.** The recipe inflates each GZIP CVVR to exactly its record span
and concatenates the records in order. It then byte-swaps every big-endian
float32 to little-endian. No arithmetic is applied, so the emitted bits are
the archived values.

**Missing values.** A 6 s record is kept only if all 65 values on **all three
axes** lie in [VALIDMIN 1e-30, VALIDMAX 1e31]. That rejects -1e31 fill,
NaN/inf, zeros and negatives, and it keeps a day's three samples
record-aligned. A day with fewer than 50% valid records is dropped for all
three axes rather than swapped for another day. Dropped days are recorded in
`filtered/<id>/ingest_stats.json` and re-derived by `verify.sh`. Nothing is
interpolated or substituted. The authoring probe day (2016-06-01, v1.6.4,
not in the pinned set) had 14,400 of 14,400 records valid and no fill. The
build reports per-day fill counts.

**Value character (probe day).** Values span 1.3e-12 to 7.6e-3 nT^2/Hz,
9-9.5 decades in a day. A day-axis sample has about 48k distinct values in
936,000. Within one frequency bin the values sit on a fine per-bin step
lattice, for example a 4.8e-13 step in the top bin, with about 300-1,800
distinct values per bin per day. That points to onboard integer power
estimates times a per-bin calibration constant (and bin summation). The
values are still the archive's native calibrated float32, and they reach far
beyond u16 code ranges. The most common value holds under 0.1% of a sample.
The share of values at a bin's daily minimum (`bin_floor_fraction`, the
quantized noise floor) is under 0.01% on the probe day. Both figures are
recorded per sample in the index.

**Index fields.** Beyond the required keys, each row carries `date`,
`sample_shape`, `source_key`, `source_version`, `source_variable`, `units`,
`source_records`, `kept_records`, `dropped_records`, `min`/`max` (from the
stored float32), `distinct_values`, `top_value_fraction`,
`bin_floor_fraction` and `sha256`.

**Not emitted.** EuEu/EvEv/EwEw (electric auto-spectra, in V^2/m^2/Hz from a
different sensor), the virtual `TotalPowerB`/`TotalPowerE` sums, frequency,
bandwidth and bin-count grids, gains, flags, `Epoch`/`SPTT`/`MET` time tags
and `APID`.

## Scripts

- `download.sh` runs the self-test and checks the sources.tsv SHA-256. It
  then checks the license page and the parent DOI rights, makes a one-byte
  liveness GET, and fetches each file resumably into `.part`. A file is kept
  only if it passes the size check, the ETag check (MD5, or multipart MD5
  over 8 MiB parts) and `emfisis.py validate`. That validation covers the
  identity attributes, the variable layout and attributes, the frequency
  grid, and inflating every BuBu/BvBv/BwBw CVVR.
- `build.sh` runs the self-test, then `emfisis.py build`. It uses local files
  only.
- `verify.sh` runs the self-test, then `verify_samples.py`. That script
  re-derives each sample through an independent struct-based path (only the
  `cdf3.py` container walk is shared) and byte-compares it with the emitted
  file. It recomputes the index statistics. It rejects constant samples,
  samples with fewer than 5,000 distinct values, any single value above 5% of
  a sample, less than 4 decades of range, constant frequency bins, 1% or more
  repeated consecutive spectra, misaligned axes and a second frequency grid.
  It also checks manifest totals and the floors.
- `scripts/cdf3.py` is the pure-stdlib CDF v3 reader of the accepted
  `gfz_gracefo_fgm_acal_bnec_f64` recipe, with identical code. It already
  handles big-endian encodings. `scripts/selftest.py` builds synthetic
  NETWORK-encoded EMFISIS-shaped CDFs: REAL4 [65] over a VXR chain with a
  nested VXR and a raw VVR, plus fill, NaN, zero and negative records and a
  fill-dominated day. It checks byte-exact BE-to-LE output, agreement between
  build and verify, the multipart-ETag routine, and rejections.

## Novelty and risks

- No space-plasma wave spectral-density family exists locally at any width.
  Plasma-wave material exists only as raw u8 waveforms (Cassini RPWS,
  Voyager PWS). The nearest 32-bit spectral family is
  `mbari_mars_hydrophone_hmd_psd_f32`, which stores dB values, a linear-in-log
  regime. This recipe stores linear-unit power spanning 9-10 decades. RBSP is
  otherwise present only through `rbsp_ect_rept_l3_pitch_angle_electron_flux_f64`,
  a different instrument, quantity and width.
- 32-bit is the most saturated width. The material shares the broad
  "wide-dynamic-range positive float32" look of other space-physics
  candidates, so `zlsim.py gate` decides redundancy.
- The three axes are strongly correlated measurements of the same wave field.
  They are kept as separate series because each is a distinct archived
  variable and sensor axis; this does not split one record.
- Extraction ratio: the three kept variables are about half of each daily
  file (the E-field spectra are the rest). The recipe downloads whole files
  for ETag integrity rather than range-extracting.

## Expected scope

Realized by the build (2026-11-30): **120 samples** (40 days x 3 axes),
**449,265,180 bytes**, 112,316,295 float32 values; 149,755,060 bytes per
series. Five days have 1-5 fewer than 14,400 source records (14,395-14,399:
the CDF simply holds fewer records). Every source record passed the validity
mask (575,981 of 575,981 kept, 0 fill values), so no day was dropped.
Per-sample figures: 35,920-58,439 distinct values, top-value fraction
0.06-0.10%, `bin_floor_fraction` 0.007-0.008%, dynamic range 8.0-12.3
decades (min 1.5e-14 .. 2.1e-11, max 1.1e-3 .. 14.1 nT^2/Hz), and no
repeated consecutive spectra.
