# uOttawa variable-speed bearing rig: incremental shaft-encoder pulse voltage float64 development

## Outcome

Accepted `mendeley_uottawa_bearing_varspeed_encoder_pulse_voltage_f64` from the
Mendeley Data record v43hmbwxpm, version 2 (Huang & Baddour, University of Ottawa).

The family is the raw output voltage of a 1024-CPR incremental optical shaft
encoder (MAT variable `Channel_2`) on a bearing test rig run under time-varying
speed. It is a two-level square pulse train whose frequency follows the shaft
speed. It differs from the accepted encoder families:

- `dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64` is an absolute
  encoder whose voltage is a once-per-revolution 0–5 V sawtooth.
- `ibl_bwm_wheel_encoder_position_rad_f64` is decoded angle in radians.

The co-recorded accelerometer channel (`Channel_1`) is deliberately not
collected. Dense affine-lattice bearing vibration was already screened out as a
Strict v2 clone (`dataverse_uosv2_tapered_bearing_vibration_ch0_f64`).

## Source and rights

- Source: Mendeley Data v43hmbwxpm v2, doi:10.17632/v43hmbwxpm.2, published 2019-02-06
- Article: Huang & Baddour (2018), *Data in Brief* 21, 1745–1749
- Download: one whole-dataset zip, `public-api/zip/v43hmbwxpm/download/2`. It
  302-redirects to a presigned S3 URL that is re-resolved on each resume.
  - Size: 799,407,431 B
  - S3 ETag: `1a3301b87c51218ad7aa8e70cf1961d6-153` (matched locally)
- Members: 60 `.mat` files, 800,604,570 B uncompressed. Each is pinned by
  publisher sha256, size, CRC-32 and compressed size in `scripts/members.tsv`.
- License: CC BY 4.0. The dataset API `data_licence` (short_name "CC BY 4.0",
  url creativecommons.org/licenses/by/4.0) applies to the whole deposit.
  `download.sh` re-checks the licence, DOI, version and all 60 pins on every run.

## Shape and conversion

- **Natural record:** one 10-s, 200 kHz recording file
  (`<health>-<speed profile>-<trial>.mat`).
- **Sample:** the complete `Channel_2` vector of that file, 2,000,000 doubles.
- **Decoding:** each member is read in place from the zip. MAT v5 miCOMPRESSED
  elements are inflated to miMATRIX, and the variable is selected by name.
  The variable set must be exactly [Channel_1, Channel_2], and Channel_2 must be
  a real double [2000000, 1] miDOUBLE.
- **Output:** the bytes are written unchanged as little-endian float64. There is
  no resampling, cutting, scaling or imputation.
- **Width:** values lie on one affine non-dyadic ADC lattice and none
  round-trips through float32, so float64 is the native stored width.

## Accepted output

- Series: `encoder_pulse_voltage_channel2_f64` (primary, native_numeric, float64 LE)
- Samples: 60 (5 health conditions H/I/O/B/C x 4 speed profiles A–D x 3 trials)
- Values: 120,000,000 (2,000,000 per sample)
- Bytes: 960,000,000 (16,000,000 per sample)
- Value range: min -0.058 to -0.084 V, max 4.38 to 4.52 V per file
- Level occupancy: about 0.495 low, about 0.492 high, 1.1–1.4% between levels
- State changes: 353k–459k per file
- Distinct values: 12.9k–13.2k per file; mode fraction 0.13–0.15
- ADC step: 0.0003287745 V in every file; worst lattice residual 0.017 code
- Strict v2: STRONG
  - nearest family `local:suitesparse_tsopf_power_network_kkt_values_f64`, fdist 0.4899
  - best_bf 7.54, top op `zl.tokenize_numeric_sorted`, transformer gap -8.78%
  - no redundant, sibling, fill or interleave flags

## Judge checks

- **Gate:** `gate.py staging/<id>` passed with no warnings.
- **Verify:** I re-ran `verify.sh` and it exited 0. It inflated every member
  with its own zip and MAT reader, checked CRC and publisher sha256,
  byte-compared all 60 samples, and confirmed the manifest totals and the
  common ADC step.
- **Bytes:** I read the samples with standard-library `struct`, four files in
  full and the first 100k values of all 60.
  - Two noisy levels: median about 0.036 V and about 4.21 V.
  - 0/200k values per file are float32-exact.
  - One common affine lattice (shared offset and step) across all 60 files,
    worst residual 0.0145 code.
  - Run lengths are mostly 4–7 samples per state.
  - State changes per 1-s window follow the labelled speed profiles. H-A
    (increasing) goes 30.6k→48.4k, C-B (decreasing) goes 54.3k→26.6k, O-D falls
    then rises, and B-C rises then falls.
  - Trials are independent recordings, with best state agreement 0.50–0.53 over
    lags 0–63.
- **Rights:** I opened the downloaded API JSON myself: CC BY 4.0, DOI
  10.17632/v43hmbwxpm.2, version 2, authors Huan Huang and Natalie Baddour. The
  scripts contain no credentials or stored presigned URLs. The data are lab
  machine measurements with no personal data.
- **Novelty:** `novelty.py` crashes on a malformed URL in another recipe, so I
  ran it through a /tmp wrapper that skips unparseable URLs.
  - v43hmbwxpm, uottawa and Baddour match only this staging recipe and its
    ledger row. The registry and the downstream corpus have no match.
  - No same measurement type or instrument line. The nearest vocabulary entries
    are the absolute-encoder sawtooth voltage and the encoder angle in radians.
- **Volume:** the recipe takes the full population (60/60) under the 1 GB cap.
  The 800 MB download is about 0.83x the kept bytes. About half of each MAT file
  is the excluded accelerometer channel, and there is no per-file path because
  per-file URLs are Cloudflare-challenged.
