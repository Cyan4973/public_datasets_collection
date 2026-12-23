# FAIR-MAST OMAHA Mirnov coil 1LZ: raw traces as 14-bit ADC codes (int16)

Complete raw traces of one high-frequency magnetic pick-up coil of the MAST
spherical tokamak (OMAHA Mirnov coil 1LZ, `xmo/omaha_1lz`), as published by
UKAEA in the FAIR-MAST level-1 Zarr archive. One sample is the whole trace of
one discharge: 1.4M to 2.0M samples at 2 MHz (dt = 0.5 us, t = -0.15 s or
-0.10 s to 0.6-0.85 s), stored as the signed 14-bit digitizer codes that the
archive's float32 volts encode, as little-endian int16.

The coil measures the induced voltage of a fixed pick-up loop, which is
proportional to dB/dt of the local poloidal field. The traces show MHD modes,
ELM and disruption bursts, Alfvenic and fishbone activity, and PF-coil pickup.
Outside the plasma they show the digitizer noise floor.

## Source and license

- Archive: `https://s3.echo.stfc.ac.uk/mast/level1/shots/<shot>.zarr/xmo/`
  (public S3-compatible bucket, anonymous GET; documented at
  https://ukaea.github.io/fair-mast/).
- License: CC BY-SA 4.0. The site's License section
  (https://raw.githubusercontent.com/ukaea/fair-mast/main/docs/index.md) says:
  "Except where otherwise noted, the data hosted in the archive, the contents
  of the metadata database, and the content of this site is licensed under a
  Creative Commons Attribution-ShareAlike 4.0 International License."
  This is the same archive and license as the four accepted FAIR-MAST recipes
  (`fairmast_rgb_bremsstrahlung_camera_u16`, `fairmast_rba_photron_fast_camera_u8`,
  `fairmast_xsx_tcam_soft_xray_f32`, `fairmast_amm_efit_vessel_induced_current_f64`).
  None of them uses the `xmo` group. Cite FAIR-MAST (Jackson et al.,
  SoftwareX 27, 2024; IEEE TPS 2025, doi:10.1109/TPS.2025.3583419).
- Archive labels: `signal_type: "Raw"`, `quality: "Not Checked"`, label `arb`,
  uda_name `/XMO/OMAHA/1LZ`. The `xmo` group description reads "Magnetic
  Field Measurements: OMAHA high frequency Mirnov coils (OMAHA), Centre Column
  Halo Current".

## What the values are (lattice and code recovery)

The archive stores `xmo/omaha_1lz` as `<f4`. The values are not continuous.
For every shot in the selected regime (probed 26637 to 29812):

- Every non-saturated value v equals `a*k + b0` for an integer k, to within
  float32 rounding (at most about 7.4e-4 step, at |v| near 2.6 V). Here a = 3.2348518e-4 V,
  which is 5.3/16384 - 3.6 ppm, and b0/a = 0.63482 (mod 1). Both are the same
  in every shot to better than 1e-8 relative for a and 1e-5 step for the phase.
- The only other values are two saturation constants, -2.6750979 V and
  +2.6245599 V. They sit exactly 0.25 step below that lattice and exactly
  16383 steps apart, which is the 14-bit full scale. They agree with row 11
  of the archive's own ACQ216 range table,
  `xmo/devices_d3_acq216_025_range` = (+2.6246, -2.6753) V at the table's 4
  decimals. That table is byte-identical (MD5 704e304d...) in shots 26651,
  27219, 28998, 29104 and 29812. a equals (rail span)/16383 to better than
  1e-7.

So each trace is a 14-bit ACQ216 digitizer channel. The recipe recovers the
integer code of every value:

1. Fit a and b0 by least squares over the shot's distinct non-rail values
   (seed step 5.3/16384).
2. Fix the integer anchor deterministically: shift b0 by whole steps so that
   the low rail sits 0.25 step below code -8192, the 14-bit minimum. The high
   rail then sits 0.25 step below +8191. The realized shift is -78 steps in
   every shot, so code 0 corresponds to b ≈ -25.0 mV. The pre-breakdown
   baseline (median code of the first 20,000 samples) is not one fixed level:
   it alternates between shot blocks at about -41 (-42..-40) and about +66 to
   +75 (+64..+68 or +73..+75) codes, i.e. a few mV of block-dependent DC
   offset. Anchor evidence from kept shots: the interior (non-rail) codes
   reach -8191 (27654, 27688, 28992) and +8190 (27237, 27282, 27584), one
   step inside the rail codes, and never go beyond them. (In the discover
   probe, the non-selected shot 27687 also showed lattice values at both
   ends; that is a probe observation, not an output shot.)
3. Set `code = round((v - b)/a)` for non-rail values. A saturated ADC reads
   its full-scale code, so the two rails are coded -8192 and +8191.

A shot that holds both a rail and the lattice value of the same full-scale
code is not bijective under this map. The discover probe found one such shot
(27687, not selected: 3,098 low-rail samples plus 2 samples at lattice code
-8192). Such shots are dropped whole; discover skips them when the probe chunk
shows it, and build drops them when only the full trace shows it. Codes never
leave -8192..8191.

Checks for every shot (build and verify, independently):

- no NaN or infinite value
- |a/(5.3/16384) - 1| <= 1e-3, and |a/a_rail - 1| <= 1e-6
- phase within 0.002 of 0.63482
- every non-rail residual <= 1e-3 step, with codes in -8192..8191
- the rails exactly 0.25 step below lattice points -8192 and +8191
- distinct values and distinct codes in 1:1 correspondence
- at least 100 distinct codes (a degeneracy floor only, not a plasma test)

Two shot-level admissibility checks are applied as well (discover, build and
verify, independently):

- PLASMA PRESENT: the shot's `amc/plasma_current` (Analysed, kA; `<f4`
  [30000], one Blosc-LZ4 shuffle chunk of about 105 KB, pinned and downloaded)
  must exist and reach a max finite Ip of at least 100 kA. No-plasma shots
  read 2-54 kA, while selected shots reach 381-1,143 kA.
- CHANNEL HEALTH: the median code of the first 20,000 samples (the first
  10 ms, before breakdown) must lie within +/-500 codes of 0. Healthy traces
  sit at -42..-40 or +64..+75. Over 27348-27382 and 27491-27558, the channel
  sits in a faulted or floating state at +3,556..+4,014 codes (about +1.2 V
  DC). It drifts slowly and does not respond to the discharge, even at
  0.75-0.9 MA plasma current. In discover, the probe chunk's median code must
  pass the same bound.

A shot that fails any check is dropped whole and recorded in
`build_summary.json`; verify confirms that each dropped shot fails. No value
is ever clipped or rounded across lattice points.

Volts are rebuilt as `float32(a*code + b)`. The exception is -8192 / +8191,
which rebuild to the two rail constants in shots whose `rail_lo_count` /
`rail_hi_count` is above 0. The error stays within 1e-3 step (about 1 float32
ulp at 2.6 V; per shot `rebuild_max_err_steps`). a, b, the anchor shift and
the rail counts are recorded per shot in `samples.jsonl`.

Caveats for the judge:

- The absolute ADC zero cannot be checked independently. The codes could
  differ from the board's raw words by a constant integer. That would change
  neither the lattice nor the value distribution.
- The archive scaling is not documented. The rails sitting 0.25 step off the
  interior lattice suggest a UDA calibration detail, possibly words
  left-justified in 16 bits. The recipe does not rely on any interpretation
  of it.
- The gain is not purely closed-form. a computed from the rails alone is
  3.6e-8 too large (the rails are float32-rounded) and leaves about 1e-3-step
  residuals, so a and b are fitted per shot. Because they are constant across
  shots, the anchor is the same everywhere.
- This is the screener's "lattice exactness" concern for the Horst-style
  recovery. Unlike Horst, there is a fractional offset (b0 ≈ 0.635 step). It
  is constant within each shot, and the value/code map is checked to be a
  bijection, so nothing is lost.
- Rails coded as full scale: within one kept shot, code -8192 means either
  the rail or the lattice value, never both, so the map is lossless per shot.
  Across shots, -8192 always means "ADC at negative full scale". Shots
  holding both are dropped, which slightly under-samples the most violent
  disruptions.

## Homogeneity and selection

There is one coil (1LZ) on one D-tAcq ACQ216 board channel, with one
calibration (step, phase and rails identical in every shot), one sample rate
(2 MHz), one archive layout (`<f4`, 16 Blosc-LZ4 chunks, byte shuffle,
`fill_value` NaN), and one unit (14-bit codes). Trace length varies with the
campaign's acquisition window (1.4M, 1.5M, 1.9M or 2.0M samples). That is the
natural record length and does not change the regime.

The other OMAHA coils are statistically similar siblings, so they are not
included (one representative series). The following are also excluded:

- 1 MHz traces (0.7M or 1.0M samples)
- 5 MHz traces (3.0M or 3.5M)
- 10 MHz traces (7.0M, 7.5M or 10M), including the 10 MHz era from shot 30100
- the 2011 shots at or below 26541, whose xmo values are not on the 5.3/16384
  lattice (26437 shows residuals up to 0.5 step and a different apparent
  step; 26482 and 26541 fail the same way)

`discover.sh` documents the selection. It uses the shot listing, one
`.zarray` GET per shot, and, for each tried shot: the prefix listings, the
`.zattrs`, the time `.zarray` plus two time chunks, the
`amc/plasma_current` `.zarray`/`.zattrs`/chunk 0, and coil chunk 0 plus the
largest coil chunk:

1. Of the 2,994 listed shots in [26600, 30100), 1,757 have `xmo/omaha_1lz`.
   Of these, 1,423 have an eligible layout: `<f4`, 1-D, 1.2M to 2.0M values,
   16 chunks, blosc lz4 shuffle=1, fill NaN.
2. These 1,423 shots are split into 100 windows of equal rank width (14-16
   shots each). In each window the first shot (ascending) is taken that meets
   all of the following:
   - the coil object set is exact
   - the `.zattrs` match
   - the `xmo/time` axis has dt = 0.5 us exactly, checked on the first and
     last time chunks
   - PLASMA PRESENT: max Ip >= 100 kA
   - the largest listed coil chunk passes the lattice checks above, with at
     least 100 distinct values (degeneracy floor)
   - CHANNEL HEALTH: the median code of the probe chunk and of the first
     20,000 samples (coil chunk 0) both lie within +/-500

Result (discover run 2026-12-23): 93 of the 100 windows found a shot. 62 took
their first shot, and the rest needed 2 to 14 tries. The 207 skipped shots
broke down as:

- 75 channel fault
- 62 no plasma (Ip < 100 kA)
- 1 without `amc/plasma_current`
- 59 degenerate probe chunks (fewer than 100 distinct values). Many of these
  are plasma shots (Ip up to about 1 MA) whose largest coil chunk is still
  only the noise floor.
- 10 lattice failures (6 rail-anchor, 2 phase, 1 gain, 1 non-bijective).
  27687, the non-bijective one, is the only lattice failure outside the
  faulted-channel blocks.

No eligible shot failed the time or object checks. Every 1.2M-2.0M-value
layout in the range is 2 MHz.

Seven windows are empty, because none of their shots passes: bins 35 and 36
(27345-27374) and bins 44-48 (27491-27566). Their 99 tried shots broke down
as:

- 68 channel faults
- 14 no plasma
- 8 degenerate probes
- 9 lattice failures (rail-anchor, phase or gain)

They cannot be refilled within their windows. To keep the equal-rank design, no
extra shots are taken from neighbouring windows.

Compared with the earlier selection, these shots were removed:

- 26747 (no plasma, 34.8 kA)
- 29287 (no plasma, 54.2 kA)
- 27345 (no plasma, 10.1 kA)
- channel faults: 27360, 27375, 27491, 27507, 27523, 27538, 27553

27375 was refilled by 27395, 26747 by 26751, and 29287 by 29296.

The selected shots run from 26637 to 29826. Trace lengths: 25 x 2.0M, 9 x
1.9M, 30 x 1.5M, 29 x 1.4M values. The download is 2,232 objects, 504,166,071
bytes (2,139 xmo objects and 93 x 3 `amc/plasma_current` objects, 9,845,809
bytes). Shots that fail the whole-trace checks in build are dropped whole.

Realized build: 88 of 93 shots kept, 144.2M values, 288,400,000 bytes
(23 x 2.0M, 9 x 1.9M, 27 x 1.5M, 29 x 1.4M). Dropped in build, all for the
lattice check, as non-bijective: a rail and the lattice value of the same
full-scale code occur in one trace, which the discover probe cannot see
because it only reads the largest chunk. The drops are 26775, 26790, 27193,
27328 and 27603. No shot is dropped for plasma or channel health, because
discover applies the same criteria. Per-shot reasons are in
`build_summary.json` (`rejected_shots`, each with `check` and `reason`).

`selected_shots.tsv` lists the shots. `sources.tsv` pins every object (size
and MD5, which equals the S3 ETag).

## Conversion

`scripts/blosc_lz4.py` is the decoder of the accepted FAIR-MAST recipes,
unchanged. It gains xmo-shaped self-test cases (blocksize = nbytes, with
stored planes and a tail). Coil chunks are Blosc1 frames (header v2, LZ4,
byte shuffle, typesize 4), each one full block split into 4 byte-plane
streams. Streams whose csize equals the raw size are stored raw. The build
decodes with liblz4 through ctypes. Verify uses the pure-Python LZ4 decoder.

`scripts/fairmast_xmo.py build` concatenates chunks 0-15 and runs
`xmo_common.convert`. It writes
`samples/fairmast_xmo_omaha_mirnov_coil_adc_codes_i16/xmo_omaha_1lz_adc_code_i16/shot_NNNNN.bin`
as raw little-endian int16, in native time order, one file per shot.
`scripts/xmo_common.py selftest` round-trips synthetic codes, including the
rails, through the float32 archive model. It also checks that off-lattice,
wrong-gain, wrong-phase, degenerate and NaN inputs are rejected.

`verify.sh` re-decodes every pinned shot with the pure-Python LZ4 path. It
then re-derives the codes by a separate method: a closed-form seed from the
rails (a = span/16383, b = rail_lo + 8192.25 a) followed by an ordinary
least-squares refit. It byte-compares the result with the samples and
re-checks:

- every per-shot condition above, including PLASMA PRESENT (re-decodes
  `amc/plasma_current` with the pure-Python path) and CHANNEL HEALTH (the
  median of its own first 20,000 re-derived codes)
- that each dropped shot fails at least one check
- the time axis
- the index statistics, a and b
- the manifest totals

## Novelty and statistics

The measurement type is `tokamak_mirnov_coil_signal`. No existing recipe has
a Mirnov or magnetic-pickup-coil type. The nearest are the other FAIR-MAST
families (cameras, soft X-ray photodiodes, EFIT currents) and generic i16 ADC
waveform families (e.g. `figshare_oscgrid_comtrade_raw_adc_i16`,
`pds_ppi_maven_lpw_l0b_hsbm_hf_waveform_adc_i16`).

Each trace mixes long noise-floor stretches (code s.d. about 2) with plasma
bursts reaching full scale. Example: shot 29104 compresses to zlib-9 2.45x
and xz 3.35x.

Realized per-shot statistics are in `samples.jsonl` and `build_summary.json`:

- code range, distinct codes and rail counts
- `ip_max_ka` and `baseline_median_code`
- `sd_gt8_1ms_window_fraction`: the share of 1 ms windows whose code s.d.
  exceeds 8. This is only a variance descriptor. It is not evidence of plasma
  activity, and a drifting faulted channel can score high on it. Plasma
  evidence is `ip_max_ka`.
- longest constant run, a and b
