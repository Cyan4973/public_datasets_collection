# FAIR-MAST OMAHA Mirnov coil 1LZ 14-bit ADC code int16 development

## Outcome

Accepted `fairmast_xmo_omaha_mirnov_coil_adc_codes_i16` after one repair cycle.

The recipe collects complete raw traces of one MAST high-frequency magnetic pick-up coil, OMAHA Mirnov coil 1LZ (`xmo/omaha_1lz`). Each trace covers one plasma discharge and is stored as the native signed 14-bit D-tAcq ACQ216 digitizer codes that the archive's float32 volts encode.

It is the fifth FAIR-MAST recipe. The others are `fairmast_rgb_bremsstrahlung_camera_u16`, `fairmast_rba_photron_fast_camera_u8`, `fairmast_xsx_tcam_soft_xray_f32` and `fairmast_amm_efit_vessel_induced_current_f64`. It is the first to use the `xmo` magnetics group. The measurement type (`tokamak_mirnov_coil_signal`) is new to the corpus, while the modality (1-D int16 ADC time series) is not. This is new_quantity novelty.

Repair 1 fixed the selection. The first build admitted 8 faulted-channel traces (sitting at about +1.2 V DC and not responding to the discharge) and 2 no-plasma shots. Discover, build and verify now apply a PLASMA PRESENT check (max `amc/plasma_current` >= 100 kA) and a CHANNEL HEALTH check (median code of the first 20,000 samples within +/-500). The affected windows were refilled.

## Source and rights

- Source: UKAEA FAIR-MAST level-1 Zarr archive, `https://s3.echo.stfc.ac.uk/mast/level1/shots/<shot>.zarr/` (public S3-compatible bucket, anonymous GET).
- Objects fetched, per shot:
  - `xmo/omaha_1lz/{.zarray,.zattrs,0..15}`
  - `xmo/time/{.zarray,0,last}`
  - `amc/plasma_current/{.zarray,.zattrs,0}`
- Totals: 2,232 objects, 504,166,071 bytes. Every object is pinned by size and MD5 (= S3 ETag) in `sources.tsv`.
- License: CC BY-SA 4.0. The License section of https://ukaea.github.io/fair-mast/ (source `docs/index.md`) reads: "Except where otherwise noted, the data hosted in the archive, the contents of the metadata database, and the content of this site is licensed under a Creative Commons Attribution-ShareAlike 4.0 International License."
- Citation: Jackson et al., SoftwareX 27 (2024); IEEE TPS (2025), doi:10.1109/TPS.2025.3583419.

## Shape and conversion

**Natural record.** One natural record is the complete `xmo/omaha_1lz` trace of one shot: 1-D, sampled at 2 MHz (dt = 0.5 us, verified from the time axis), starting at t = -0.15 s or -0.10 s. It is stored as 16 Blosc1/LZ4 byte-shuffled float32 chunks. Every sample is kept, including the pre-breakdown and post-plasma noise floor and saturated samples.

**Lattice.** Every non-saturated archive value lies on v = a*k + b:
- a = 3.2348517e-4 V, which is 5.3/16384 - 3.6 ppm and equal to the rail span / 16383;
- phase b/a mod 1 = 0.63482;
- residual at most 8.1e-4 step (float32 rounding).

The two saturation constants, -2.6750979 V and +2.6245599 V, sit 0.25 step below lattice codes -8192 and +8191. They match the archive's ACQ216 range-table row.

**Code recovery.**
1. Fit a and b per shot by least squares over the shot's distinct non-rail values.
2. Fix the integer anchor deterministically from the rails. The realized shift is -78 steps in every shot.
3. Set code = round((v - b)/a). The rails map to the full-scale codes -8192 / +8191.

Each shot must pass all of these checks:
- a within 0.1% of nominal and within 1e-6 of the rail gain;
- phase within 0.002 of 0.63482;
- interior residual within 1e-3 step;
- codes inside -8192..8191;
- distinct values in bijection with distinct codes;
- at least 100 distinct codes;
- the plasma and channel-health checks.

A failing shot is dropped whole, never clipped. Per-shot a, b, anchor shift, rail counts, ip_max_ka and baseline_median_code are written to `samples.jsonl`, so volts rebuild to within 7.4e-4 step.

**Selection.**
- Population: 1,423 layout-eligible 2 MHz shots in [26600, 30100).
- Excluded: the 10 MHz era (>= 30100) and the off-lattice 2011 shots (<= 26541).
- Design: 100 equal-rank windows; the first admissible shot in each window is taken.
- Result: 93 windows filled. Seven windows (27345-27374 and 27491-27566) have no admissible shot and stay empty; nothing is borrowed from neighbouring windows.
- Build drops: 5 shots (26775, 26790, 27193, 27328, 27603), all non-bijective because a rail and the lattice value of the same full-scale code occur in one trace.

## Accepted output

- Series: `xmo_omaha_1lz_adc_code_i16` (primary, native_numeric, int, 16-bit, little-endian)
- Samples: 88 (23 x 2,000,000, 9 x 1,900,000, 27 x 1,500,000, 29 x 1,400,000 values)
- Primary values: 144,200,000
- Primary bytes: 288,400,000
- Aggregate sha256: `c7054a1ae3758a0caf64ba235ce4991a36a7a0718554131095ebcd56668bf9d7`
- Shot span: 26637-29826. Ip max is 381-1,143 kA (median 791 kA).
- Baseline median code: -42..+75, in two campaign-block DC levels at about -41 and about +70..+75.
- Codes span -8192..8191. Distinct codes per shot: 426-13,927. Shots with rail samples: 61. Longest constant run: 45 samples (shot 26941).
- Lattice: a from 3.2348517314e-4 to 3.2348517871e-4 V; phase 0.634815-0.634822; max interior residual 8.1e-4 step; rebuild error at most 7.37e-4 step.
- Strict v2: verdict OK. Best bruteforce ratio 3.4531 (top op `zl.delta_int`); production gap -6.46%.
- Nearest family: `tr_train:isd_dewp` (fdist 0.1945, d_bf 0.085, c_top3 0.046; not a clone).
- Strict v2 flags: no redundant series, no sibling clones, no fill warnings, no interleave warnings.

## Judge checks

- **Gate.** `gate.py` passes with no warnings: 88 samples, 144.2M values, median 1.5M values per sample.
- **verify.sh.** I ran it myself: exit 0 in 51 s. All 88 shots were verified byte-for-byte against an independent pure-Python LZ4 decode and a closed-form-seeded refit. All 5 drops were confirmed as not_bijective.
- **Byte survey (all 88 samples, `array('h')`).**
  - Every shot is a whole trace, and every sha256 is unique.
  - Mode share is 2.3-13.4%.
  - Plasma-phase s.d. (t = 0.05-0.30 s) exceeds pre-breakdown s.d. in every shot, so each trace responds to the discharge.
  - No +3,600-code faulted-channel traces and no no-plasma shots remain.
  - The 1.4M-sample block (29296+) has a pre-breakdown s.d. of about 9 codes. I traced it to a slow drift in the first 10 ms (lag-200 autocorrelation 0.96; the 25 ms envelope returns to s.d. about 2). It is solenoid pickup from the later t0, not a defect.
- **Own conversion check.** I decoded shots 29296 and 27584 from the raw chunks and checked every value against its stored code. Worst residuals were 1.95e-4 and 7.37e-4 step, the rails map only to -8192/+8191, and the value-to-code map is a bijection.
- **Rail anchor.** In shots 27654, 27688, 28992, 27237, 27282 and 27584, the count of code -8192 equals rail_lo_count and the count of +8191 equals rail_hi_count. Interior codes reach -8191/+8190 right next to the rails. The anchor shift is -78 in every shot.
- **Rights.** I fetched the FAIR-MAST `docs/index.md` License section myself; it covers the archive data under CC BY-SA 4.0. A grep of the scripts found no credentials, and build.sh makes no network calls.
- **Novelty.**
  - `novelty.py --type/--instrument`: 0 matches.
  - `--archive`: only the other FAIR-MAST recipes (xsx f32, amm f64).
  - `--terms mirnov omaha 'pick-up coil' dB/dt`: no registry or downstream hits.
  - `--url` crashes with an 'Invalid IPv6 URL' tool bug that affects the novelty tool, not the recipe.
- **Prior repair.** All repair-1 items are done:
  - plasma and health checks in discover, build and verify;
  - the distinct-value test relabeled as a degeneracy floor;
  - the selection re-pinned with the Ip objects;
  - README and manifest counts corrected, with the anchor evidence now citing kept shots.
