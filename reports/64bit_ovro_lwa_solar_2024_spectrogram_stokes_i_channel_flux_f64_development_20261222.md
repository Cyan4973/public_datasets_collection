# OVRO-LWA 2024 solar spectrogram Stokes-I channel flux float64: development report

## Outcome

Accepted `ovro_lwa_solar_2024_spectrogram_stokes_i_channel_flux_f64`. It has one primary series, `ovro_lwa_stokes_i_32mhz_flux_density_f64`: the Stokes-I solar radio flux density at 32.264 MHz.

- The source is the OVRO-LWA (Owens Valley Long Wavelength Array) Level-1 all-day beamformed dynamic spectra for 2024, reprocessed by NJIT in February 2026.
- Each sample is one observing day's complete time series for one fixed frequency channel.
- The local corpus has no other OVRO-LWA material. Other solar-radio families come from different instruments and widths: RSTN SRS spectrograph (u8), RSTN RSP fixed-frequency flux (i16), and Wind/WAVES TNR spacecraft PSD (f64, kHz).
- Novelty kind: `new_source`.

## Source and rights

- Source: `s3://ovro-lwa-solar/spec_fits/2024/YYYYMMDD.fits`, anonymous HTTPS on us-west-2. The listing has 347 keys and is not truncated.
- Regime: FITS `DATE` 2026-02-22..24, `BITPIX -64`, cube `[2 Stokes][1][731 channels][NAXIS1 time]`, FREQMIN 15.037 MHz, FREQMAX 84.901 MHz, `BUNIT 'jy'`.
- Pinning: each key's Size, ETag, LastModified, NAXIS1, header SHA-256, row offset, row SHA-256 and SFREQ offset are recorded in `sources.tsv`.
- License: CC BY 4.0. The AWS Open Data registry entry `datasets/ovrolwasolar.yaml` says "License: Creative Commons Attribution 4.0 International, CC BY 4.0", and its resources section names "all-day spectrogram products under `spec_fits/YYYY/`". The NJIT data-products wiki repeats the grant. Attribution to OVRO-LWA / NJIT is required.

## Shape and conversion

- **Natural record.** One observing day's spectrogram file. The full Stokes-I plane is 0.5–1 GB per day, so the bounded subset is one fixed-channel row per day. Channel 180 was picked as the least-flagged of the probed channels. The row is contiguous in the file and is never tiled.
- **Plane semantics.** Plane 0 is Stokes I, per the producer's `lwa-solar-util` `lwasolarutl/spec.py` (`spec_I = data[0, 0]`, `spec_V = data[1, 0]`). Plane 1 (Stokes V) is never used.
- **Offsets and frequency.** The row offset is `2880 + 180·NAXIS1·8`. The channel frequency is read from the SFREQ BINTABLE, and its float32 bits `0x3d04272b` (32.2639 MHz) are pinned. Spacing is uniform at 95.7 kHz.
- **Conversion.** Each 8-byte element has its byte order reversed. There is no scaling, rounding or reordering.
- **Missing values.** Exact 0.0 (flagged intervals) and NaN are kept bit-exact and counted per sample in the index.
- **Drops.** A day is dropped when it meets any of these conditions:
  - zero+NaN share ≥ 10%;
  - constant or all-NaN row;
  - median of finite non-zero values outside [1e-3, 1e3].
- **Why the scale bounds.** Kept day medians run 0.08–99. The 11 scale-dropped days sit at about 3e-5 (2024-03-20, 03-22..28) or 1e5–1.6e7 (2024-01-04, 01-05, 01-17), a different uncalibrated or mis-scaled regime separated by more than 3 decades.
- **Width.** The producer writes binary64 natively.
  - Only 0.245% of values are float32-exact, and stored mantissas use 52–53 bits.
  - x·1e4 has a median of 26 significant bits, and about 25% of values equal f32(x·1e4)/1e4.
  - The effective precision is therefore about 26 bits, rescaled by a decimal factor in double. This is publisher storage, not a local widening, and is disclosed in the manifest (precedent: `spdf_wind_waves_tnr_l2_psd_f64`).

## Accepted output

- Keys listed: 347. Candidate days: 334. Excluded before download (`excluded_days.tsv`): 12 days with NAXIS1 < 1000, and 1 stray 574-channel 2024-07 product (20240321).
- Dropped at build: 20 days (9 flagged share, 11 calibration scale), each listed with its reason in `filtered/<id>/ingest_stats.json`.
- Primary samples: 314.
- Primary values: 38,773,823.
- Primary bytes: 310,190,584.
- Sample size: min 3,504, median 125,348.5, max 174,536 values.
- Kept exact zeros: 32,994 (0.085%). Kept NaN: 80.
- f32-exact share: 0.00245.
- Downloaded bytes: 322,475,730 (rows 319,383,088 plus headers, SFREQ blocks and listing).
- Index `samples.jsonl` SHA-256: `21be9cf78881480c661467c6c2bf084529f8b4614c0dd6e7a6cd852d6f3f3d83`.
- Strict v2: STRONG.
  - best_bf 2.2223, top op `zl.delta_int`, production gap -34.13%.
  - Nearest: `tr_train:mdpl2_dm_particle_y_f64` at fdist 0.068, but d_bf 0.251 and c_top3 0.299, so not a clone.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate.** `python3 tools/autocollect/gate.py staging/<id>` passes with no warnings.
- **Verify.** I re-ran `bash staging/<id>/verify.sh`: exit 0 in 33 s, `samples=314 of 334 ... f32_exact_share=0.00245 VERIFY OK`.
  - verify independently re-derives every sample (its own card parser, slice byte reversal, struct) and re-applies the drop policy.
  - build.sh reads only `.data/downloads`, and all 334 row SHA-256 values are pinned.
- **Upstream identity.** Two 4096-byte mid-row range GETs from S3 (20240616, 20241108) are byte-identical to the downloaded rows. In the downloaded SFREQ block, channel 180 is 32.2639 MHz, with neighbours 32.168 and 32.360 MHz.
- **Rights.** I fetched `ovrolwasolar.yaml` live: CC BY 4.0, covering `spec_fits/YYYY/`. Scripts contain no credentials.
- **Bytes.** struct decoding over all 314 samples, with 9 examined in depth.
  - All values are positive. Quiet-Sun level is about 1, and the largest medians and maxima (up to 1,711) fall on the 2024-05-08..11 storm days.
  - Adjacent duplicates are 0 in 8 of the 9 deep-checked samples (2 in one), with 99.5% or more distinct values. There are no duplicate samples and no repeated windows.
  - The 26-bit structure of x·1e4 is the same in every inspected sample.
  - Within-day low-gain segments (30–100× low) on 11 days cover 0.15% of values. They have the same precision structure as the rest, so they are the same generation process, not a second regime.
- **Novelty.**
  - `novelty.py` `--url` (ovro-lwa-solar, ovsa.njit.edu) finds no match.
  - `--terms` matches only other solar-radio instruments.
  - `--type radio_dynamic_spectrum` finds only 8-bit families. `--instrument` and `--archive` return 0.
  - Downstream: no match.
