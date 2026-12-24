# DANDI:000217 mouse intranasal thermistor sniff voltage, float64

One sample is one distinct behavioural session recording: the complete
`/acquisition/sniff_signal/data` series of one session NWB file from Findley
et al. (2021). The mice search freely for an odour source in a two-alternative
gradient task. Each value is the amplified output voltage of a thermistor bead
implanted in the mouse's nasal cavity, sampled at 800 Hz. Values are native
little-endian float64 and are written unchanged.

- Source: DANDI:000217, "Sniff-synchronized, gradient-guided olfactory search
  by freely moving mice -- Behavioral Dataset", published version
  `0.220125.2004`. It has 1,121 NWB assets and 25 subjects (2.15 GB).
- License: the version metadata says `"license": ["spdx:CC0-1.0"]` and access
  is `dandi:OpenAccess`. Every used asset record is also `dandi:OpenAccess`.
  `download.sh` re-checks this on every run. The dataset citation in
  `manifest.toml` is copied verbatim from the version's `citation` field; the
  eLife paper (doi:10.7554/eLife.58523) is cited alongside.
- Output (realized, build of 2026-12-23): 26 distinct recordings from 11
  mice, 52,155,925 float64 values (median 1,976,400 per session, 40-46 min),
  417,247,400 bytes. Per mouse: 2054: 6, 2073: 4, 2064/2065/2066/2068/2070/
  2071/2072: 2 each, 2069: 1, 2086: 1. The 122 files hold 27 distinct sniff
  arrays: 95 files are byte-identical copies of another file's array, and one
  distinct array (mouse2070_ses01_obj-1rgzk14, with its copy
  mouse2070_ses02_obj-indu4u) is excluded for amplifier rail saturation (see
  Values).
- Download: all 122 session files, 1,964,202,076 bytes, plus about 2.5 MB of
  API JSON.

## Sensor (confirmed from the eLife methods)

The paper's Methods (Thermistor implantation; Equipment) say:

- "To measure respiration during behavior, thermistors were implanted between
  the nasal bone and inner nasal epithelium of mice."
- "intranasally implanted thermistors (TE Sensor Solutions, #GAG22K7MCD419)
  ... run through a custom-built amplifier (Texas Instruments, #TLV2460 ...)".

So the sensor is a thermistor, not a pressure cannula. A cannula was used only
in a validation figure (Figure 1—figure supplement, simultaneous thermistor
and cannula in different nostrils); that data is not in these files.
Inhalation cools the bead and exhalation warms it, so the voltage is a
quasi-periodic respiration trace on a slowly drifting baseline.

## Time base: the `rate` attribute is a sample interval

`/acquisition/sniff_signal/starting_time` is a scalar 0.0 with attributes
`rate = 0.00125` and `unit = 'seconds'`. NWB defines `rate` in Hz, but 0.00125
can only be the sample interval in seconds (800 Hz). The sample counts agree:
1,942,725 to 2,189,725 samples in the probed files are 40.5 to 45.6 minutes
at 800 Hz, which matches the session length. The index records the value as
`sample_interval_s`. The policy requires exactly 0.00125 in every kept
session.

## Selection

There is one deterministic rule, pinned in `sessions.tsv` and re-derived from
the live listing on every download and build. Step 4 is applied by the build to
the downloaded data.

1. Of the 1,121 assets, keep the files larger than 1,000,000 bytes. There must
   be exactly 122. These are the session files (15.6-18.1 MB, sniff plus
   tracking). The other 999 are trial-table files of at most 0.2 MB and hold
   no sniff data.
2. Group them by mouse. Only 11 of the 25 subjects have session files:
   2054 (13), 2064 (2), 2065 (11), 2066 (3), 2068 (10), 2069 (4), 2070 (5),
   2071 (46), 2072 (4), 2073 (23), 2086 (1).
3. Take all 122 files, in (mouse, session number, path) order.
4. Keep the first file carrying each distinct sniff array. A file whose whole
   sniff array is byte-identical (same SHA-256) to an earlier file's is a copy.
   It is excluded and listed in that sample's `identical_copies` and
   `identical_copy_asset_ids` index fields.

### Repeated sniff arrays in the source

The source repeats sniff arrays byte for byte across many session files of the
same mouse, while the trial tables and tracking data in those files differ.
The first download, of 38 evenly spaced files, showed this: 16 of the 38
sniff arrays were exact copies of other files' arrays. A range probe then
fetched the first 2,048 values of every one of the 122 files at byte 3,464
(2 MB in total). It found only **27 distinct arrays**:

| mouse | files | distinct arrays |
|---|---|---|
| 2054 | 13 | 6 |
| 2064 | 2 | 2 |
| 2065 | 11 | 2 |
| 2066 | 3 | 2 |
| 2068 | 10 | 2 |
| 2069 | 4 | 1 |
| 2070 | 5 | 3 |
| 2071 | 46 | 2 (one array in 13 files, another in 33) |
| 2072 | 4 | 2 |
| 2073 | 23 | 4 |
| 2086 | 1 | 1 |

Each array repeats over a run of consecutive sessions. This looks like a
conversion defect: the uploader probably reused the last sniff recording when
a session had no new one. So a session label is not reliable evidence of when
an array was recorded. Each array is still one real, complete recording from
the same sensor type and DAQ configuration, so one copy of each is emitted, under the label of its first
carrier (one of the 27, mouse2070 Session 01, is later excluded for rail
saturation). Fetching all 122 files, rather than trusting the 2,048-value probe,
lets the build compare whole arrays. The full download is 1.96 GB. The pair of
`_obj-` files that share a session label (for example 2071 Session 06: "100-0"
and "80-20") are distinct arrays in every case probed. As a second guard,
build and verify drop any recording whose first 10,000 or last 10,000 values
hash equal to those of an earlier kept recording.

The kept recordings cover all of the dataset's task conditions:
interleaved, 100-0, 80-20, 60-40 and thresholding (one 2086 session). These
are odour-concentration conditions of the task. The sensor type, DAQ step and
phase, unit and sampling rate are the same in every one; the analog front end
appears to change between early and later sessions (see Homogeneity).

## Decode

The parser is pure standard-library Python. `scripts/sniff.py` imports the
accepted strict HDF5 subset reader `nwb_hdf5.py` from
`datasets/dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64/scripts/`.
It is imported, not copied. The walk requires all of the following, and any
deviation is fatal:

- `/acquisition` contains only `sniff_signal`, with `neurodata_type`
  TimeSeries and members exactly `data` and `starting_time`;
- `data` has shape (N,), is contiguous (layout class 1) with no filter
  pipeline, is H5T_IEEE_F64LE with size 8 x N, has unit `V`, `conversion`
  1.0 and `resolution` -1.0, and has no non-zero `offset`;
- `starting_time` is a scalar contiguous f64.

In every probed file the data starts at byte 3,464 and fills about 98.8% of
the file. That is why whole files are fetched: they cost almost nothing over
range requests, and the full DANDI sha2-256 can be checked.

Downloads use the public S3 blob URL that each asset lists in its own
`contentUrl` (`https://dandiarchive.s3.amazonaws.com/blobs/...`). The
`/api/assets/<id>/download/` redirect, which yields presigned URLs that
expire, is not used. curl runs with `-fL -C - --retry 10 --speed-limit 1024
--speed-time 120` into `.part` files and no `--max-time`.

## Values

Before download, the first 100,000 values of 4 files from 2 mice were probed.
The first download confirmed the lattice on all 22 distinct arrays among its
38 files:

- every value satisfies v = (k + 0.9741124168) x 0.0006362598384555 V for an
  integer code k, within 2e-10 codes. The phase and step are identical in
  every file. The step is the smallest gap between distinct values, and every
  gap is an integer multiple of it;
- each recording has its own DC level. Most sit at 1.1-3.6 V, but six early
  sessions (2054 ses02/03/06, 2065 ses01, 2066 ses01/02) have baselines at or
  below 0 V, down to about -0.85 V. All of them lie on the same lattice with
  the same phase, so they come from the same DAQ configuration. The first
  recipe version required 0 < v < 5 V without evidence for it, and that rule
  wrongly rejected these arrays. The range bound is now only a plausibility
  check, -10 < v < 10 V;
- the amplifier saturates at two rails: about -1.398 V (code -2198) and
  +3.554 V (code 5585). Values there are clipping, not signal. Rail noise
  spreads over about 7 codes, so no single value dominates and the top-value
  test cannot see a pinned trace; a dedicated rail-share rule handles it (see
  below). mouse2070_ses01_obj-1rgzk14 drifts for about 12 minutes, then sits
  on the +3.554 V rail for minutes 12-17 and on the -1.398 V rail for minutes
  22-41: 67.3% of its values are within 8 codes of a rail, so it is excluded.
  Two kept recordings touch a rail briefly: mouse2069_ses04 (2.01% of values,
  near +3.554 V) and mouse2086_ses08 (0.28%, near -1.398 V; its brief large
  downward swings, which reach that rail, give it a much wider first-difference spread than the
  others). The kept values span -1.4017..3.5656 V (codes -2204..5603);
- each kept recording has 556-3,373 distinct values;
- almost no value is float32-exact. It is an affine lattice with a non-dyadic
  step. One distinct value, -0.30414867401123047 V, happens to be f32-exact;
  it occurs in 5 of the 26 kept recordings (all in the early negative-baseline
  group), at most 3,160 times (0.16% of that session). float64 is the honest
  carrier: it is the archive's native dtype, and a float32 rewrite would not
  be lossless.

The candidate scout measured zlib-9 at 5.1x and xz at 8.8x on 400,000 values
of 2065 Session 05.

Value policy: build excludes a session (reason recorded in
`filtered/.../ingest_stats.json`) and verify independently reaches the same
decision when any of the following holds:

- the rate attribute is not 0.00125 s;
- fewer than 100,000 samples;
- any NaN or +-Inf;
- any value off the common lattice by more than 1e-6 codes;
- a value outside (-10, 10) V;
- fewer than 64 distinct values, or a top-value share above 50%;
- float32-exact values above 1%;
- amplifier rail saturation: with integer codes k = round(v / step - phase),
  more than 5% of the session's values satisfy |k - (-2198)| <= 8 or
  |k - 5585| <= 8. The whole session is excluded, never trimmed;
- an identical copy of an earlier file's array, or a near-duplicate (the
  first or last 10,000 values hash equal to those of an earlier kept
  recording).

A different lattice step or phase would mean a different ADC configuration, so
such a session is excluded rather than mixed in. At least 25 recordings must
survive. In the realized build 26 survive: one distinct array,
mouse2070_ses01_obj-1rgzk14, fails the rail rule ('amplifier rail saturation:
67.3% of values within 8 codes of the rails'), and every other distinct array
passes. The index records `min`/`max` (from the stored float64),
`code_min`/`code_max`, `distinct_values`, `top_count`,
`float32_exact_values`, `rail_share` (values within 8 codes of a rail / N),
`repeated_consecutive_values`, the array SHA-256, the asset id and the
experiment type.

`verify_sniff.py` uses separate code for each check:

- a whole-file SHA-256 against the pinned DANDI digest;
- its own path walk;
- `struct.iter_unpack` decoding;
- a lattice test that infers each session's step from its smallest gap
  between distinct values. The inferred step must equal the pinned step to
  1e-9 relative, every value must be an integer number of steps above the
  session minimum, and the minimum must sit on the common phase;
- its own rail count: codes are counted in inferred steps from the session
  minimum, and the session is rejected when 20 x (rail count) > N.

It also byte-compares every sample with its source span, recomputes every
index field, and checks the exclusion set, the file set and the manifest
counts.

## Homogeneity

One lab, one task, one sensor type (intranasal thermistor, amplified per the
eLife methods by a TLV2460-based custom amplifier) and one DAQ configuration
with the same step and phase in every kept session. One quantity and unit
(sniff voltage, V), one 800 Hz clock. DC levels differ per mouse and session.

### Two front-end regimes (caveat)

The kept recordings fall into two visibly different groups. Measured on each
whole session in integer codes (population formulas):

| group | recordings | first-difference lag-1 autocorrelation | first-difference SD | skew of codes |
|---|---|---|---|---|
| early, baseline at or below 0 V | 6: 2054 ses02/03/06, 2065 ses01, 2066 ses01/02 | +0.17 to +0.67 | 4.5-5.8 codes | -0.71 to -1.39 |
| all others | 20 | -0.25 to -0.49 | 8.5-14.7 codes (mouse2086_ses08: 152, from brief large downward swings) | -2.1 to +1.5 |

The early group is smooth (low-passed) at the sample level; the other group
is dominated by white-like sample-to-sample noise. Both share the same DAQ
step, phase, unit and rate, so this suggests that the amplifier or its filter
changed between early and later sessions. The source documents no such
change. Both groups stay in the family as one sniff-voltage quantity, but the
recipe does not claim a single identical analog chain.

Excluded and never emitted:

- the head/body/nose tracking arrays (80 Hz video, in `processing`);
- trial tables;
- the trial-table-only files.

## Novelty (honest ranking)

The novelty kind is a new quantity in a known modality (behavioural
physiology sensors).

- `novelty.py --terms sniff thermistor 000217 Findley respiration` finds no
  recipe, registry entry, ledger entry or downstream family for nasal sniff
  or respiration voltage at 64 bits. The only hits are unrelated:
  - environmental thermistor temperatures (`pangaea_simba_..._i16`, sap flux,
    murre tags);
  - human clinical respiration waveforms (`physionet_bidmc_ppg_resp_i16`,
    downstream `bidmc_respiration_adc_i16`), which are 16-bit ADC codes from
    impedance pneumography.
- The nearest local families in representation are other affine-lattice f64
  DAQ voltages:
  - `dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64`, a 0-5 V
    wrapping sawtooth;
  - `nrel_mois_azura_wec_mooring_load_cell_lc2_f64`;
  - `nist_linear_axis_testbed_rail_degradation_imu_rate_gyro_f64`.

  The sniff trace is a narrow-band (about 0.3-0.5 V span per session)
  quasi-periodic oscillation with a different shape and value distribution,
  but these three are the likely byte neighbours.
- The binding test is Strict v2 (`zlsim.py gate`). On the realized
  26-sample build (re-run 2026-12-23) it returns verdict OK, not redundant:
  own ratio 11.77 (production geomean 12.22, gap +0.44%), top op
  `zl.tokenize_numeric_sorted`, mode share 0.0075. The nearest family is
  `household_power_uci:power_voltage` at fdist 0.1758, above the 0.15
  threshold (no d_bf/c_top3 is available for that family, so it is not a
  clone on fdist alone). Next is NOAA CORS signal strength (fdist 0.345,
  d_bf 0.149, c_top3 0.318), then the Beijing air-quality columns and USGS
  dissolved oxygen (fdist 0.40 or more). No redundant series, sibling clones,
  fill or interleave warnings. (The earlier 27-sample build, including the
  rail-saturated recording, gave fdist 0.1646 and mode share 0.128.)
- Earlier, a pilot gate ran on the 22
  distinct arrays from the first 38-file download. Verdict OK, not redundant:
  own ratio 11.93, top op `zl.tokenize_numeric_sorted`. The nearest family is
  `household_power_uci:power_voltage` at fdist 0.191, above the 0.15
  threshold. Next are the NOAA CORS signal strength (fdist 0.313, d_bf 0.163)
  and the Beijing air-quality columns (fdist 0.32 or more). None of the three
  DAQ-voltage neighbours named above is among the 10 nearest.

## Files

- `sessions.tsv`: all 122 pinned session files. Columns: order, mouse, session,
  obj, label, experiment type, asset id, path, size, dandi-etag, sha2-256,
  S3 blob URL.
- `download.sh` runs the self-test and the license and listing checks
  (`check-metadata`), fetches the 122 blobs with size and sha2-256 checks,
  then runs `inventory` (decode and value policy, writes
  `downloads/.../inventory.json`).
- `build.sh` runs the self-test, `check-metadata` from the cache, then `build`
  (re-hashes every file, writes samples, `index/.../samples.jsonl` and
  `filtered/.../ingest_stats.json`).
- `verify.sh` runs the self-test and then `verify_sniff.py`.
- `scripts/sniff.py`: selection (`discover`, used once to write
  `sessions.tsv` from the listing), metadata checks, decode, policy and build.
- `scripts/verify_sniff.py`: the independent verifier.
- `scripts/sniff_selftest.py` builds a Findley-like NWB/HDF5 file byte by
  byte, with the writer helpers imported from the OpenScope recipe's
  `selftest.py`. Both decode paths must agree on the span and on every
  statistic (including `rail_share`). 9 structural corruptions and 10
  value-policy corruptions (including a session with 8% of values on a noisy
  rail plateau) must be rejected; a negative-baseline session and one with 3%
  of values at a rail must be accepted.
