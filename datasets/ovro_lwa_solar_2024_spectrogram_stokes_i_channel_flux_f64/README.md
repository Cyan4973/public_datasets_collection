# OVRO-LWA solar all-day spectrograms 2024: Stokes-I flux density at 32.264 MHz (float64)

Status: staging draft (autocollect builder).

## What is collected

The Owens Valley Radio Observatory Long Wavelength Array (OVRO-LWA, 352
antennas) observes the Sun every day at 13-87 MHz. NJIT publishes Level-1
all-day beamformed dynamic spectra as FITS files in the AWS Open Data bucket
`s3://ovro-lwa-solar/spec_fits/YYYY/YYYYMMDD.fits`.

This recipe takes the **2024** files, which NJIT reprocessed in February 2026
(FITS `DATE` 2026-02-22..24). Their primary HDU is a big-endian `BITPIX = -64`
cube `[2 Stokes][1][731 channels][NAXIS1 time]`. Per the producer's
`lwa-solar-util` `load_spectrum_fits`, plane 0 is Stokes I and plane 1 is
Stokes V. The cube is followed by an `SFREQ` table (731 float32 GHz values,
15.037-84.901 MHz, uniform 95.7 kHz spacing), a `UT` table (mjd, ms) and one
trailing 40,320-byte extension block.

One series, `ovro_lwa_stokes_i_32mhz_flux_density_f64`: for each day, the
complete Stokes-I time series of **channel 180 (32.264 MHz)**. That is one
contiguous FITS row of NAXIS1 doubles (~0.256 s cadence, roughly 16:15-23:35
UT), stored with the producer's bits unchanged and only the byte order
reversed. One sample per observing day.

- Candidate days: 334 (of 347 keys, 12 days with NAXIS1 < 1000 and one stray
  574-channel 2024-07 product are excluded; see `excluded_days.tsv`).
- Download: about 322 MB of exact HTTP 206 byte ranges. The whole files are
  5 MB-2 GB each (~400 GB), and only the row is fetched.
- Realized primary output: 314 samples, 38,773,823 values, 310,190,584 bytes
  (median ~125,350 values per day).

## Why one channel, why channel 180, why 2024 only

- The full Stokes-I plane is 0.5-1 GB per day, so the collection unit is one
  fixed-frequency light curve per day. It is a contiguous FITS row and is
  never tiled. One channel per day (~320 MB) already exceeds the ~100 MB
  downstream need. A second channel would be the same quantity in the same
  regime, i.e. a sibling clone.
- Channel 180 had the lowest flagged (exact-zero) share among channels
  180/300/400/534 in a 5-window x 334-day probe: 1.1% zeros, 11 days above 5%.
- Other years differ in regime. 2023 has 574 channels and noise-like
  2024-07 processing. 2025/2026 use `BITPIX -32`, a 32-bit regime. Plane 1
  (Stokes V, signed, noise-like) is never bundled.

## Missing values and degeneracy

The producer writes exact `0.0` in flagged intervals and occasionally NaN.
Kept rows preserve both bit-exactly, and the counts are recorded per sample
(`zero_count`, `nan_count`). A day is dropped when its row is at least 10%
zero+NaN, or is constant/all-NaN, or is off the calibration regime (median of
finite non-zero values outside [1e-3, 1e3]). Calibrated days have medians
0.08-99; 2024-03-20 and 03-22..28 sit at ~3e-5 and 2024-01-04/05/17 at
1e5-1.6e7, a different (uncalibrated / mis-scaled) regime that would break
homogeneity. Realized: 9 days dropped for flagging, 11 for scale, 314 kept. `build.sh` and `verify.sh` apply the same
rule, and dropped days are listed in
`filtered/<id>/ingest_stats.json`. Index `min`/`max` exclude NaN and are
computed from the stored little-endian doubles.

## Width honesty

The values are native binary64. Only ~0.15-0.2% are float32-exact, and stored
mantissas use ~51 of 52 bits. But `x*1e4` has a median of 26 significant bits
and ~21-26% of values equal `float32(x*1e4)/1e4`. This suggests the producer
computed a ~26-bit Jy-domain quantity and divided by 1e4 (Jy to SFU) in
double. The header says `BUNIT = 'jy'`, while the producer tutorial says SFU;
values are kept as written. `verify.sh` fails if the f32-exact share exceeds
5%.

## Files

- `discover.sh`: lists the bucket, fetches the 347 2880-byte headers, and
  writes `sources.tsv` / `excluded_days.tsv` (pins key, Size, ETag, NAXIS1,
  DATE, header SHA-256, offsets). Documentation only; not run by the pipeline.
- `download.sh`: re-lists the bucket and requires every pinned Size+ETag to be
  unchanged. Then, per day, it fetches the header (SHA-256 pinned), the SFREQ
  block (channel 180 frequency bits pinned) and the row (length NAXIS1*8,
  sha256 sidecar). It is resumable, stall-bounded (`--speed-limit 1024
  --speed-time 120`) and requires an exact `Content-Range`.
- `build.sh` runs `scripts/build_samples.py`, which uses local files only.
- `verify.sh` runs `scripts/verify_samples.py`, an independent re-derivation
  (own card parser, slice byte reversal, struct decoding). It checks identical
  bytes, the drop policy, index fields, manifest totals, floors, and the
  f32-exact share.

## License

CC BY 4.0, per the AWS Open Data registry entry
(`datasets/ovrolwasolar.yaml`: "License: Creative Commons Attribution 4.0
International, CC BY 4.0", covering `spec_fits/YYYY/`) and the NJIT
data-products wiki ("distributed under the Creative Commons Attribution 4.0
International (CC BY 4.0) license"). Attribute OVRO-LWA / NJIT and cite the
data-products documentation.
