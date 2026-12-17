# IBL Brain-Wide Map steering-wheel encoder position (radians, float64)

Complete `_ibl_wheel.position` vectors of 84 International Brain Laboratory
(IBL) Brain-Wide Map Neuropixels sessions: one session per mouse, spread over
all 12 IBL labs. Source: the public AWS Open Data bucket
`ibl-brain-wide-map-public`. Each sample is one session's NPY float64 payload,
copied byte for byte.

## Material

The mouse turns a steering wheel to move a visual stimulus in the IBL
decision task. The wheel drives a 1024-PPR rotary encoder. In ephys sessions
the encoder channels are acquired on the FPGA and decoded X4, which gives
4096 ticks per revolution. IBL's extractor (`ibllib/io/extractors/ephys_fpga.py`,
`_rotary_encoder_positions_from_fronts`, `WHEEL_TICKS = 1024`, `coding='x4'`)
emits one value per encoder transition:

    p = -np.cumsum(p) / ticks * np.pi * 2 * radius / 4      (radius = 1 -> radians)

So the series is an event-driven unit-step walk on the lattice
q = 2π/4096 = 0.0015339807878856412 rad. It has long monotone runs while the
wheel turns and ±1-tick jitter during quiescence. Because the extractor
negates the cumulative sum, zero positions are stored as `-0.0`. The early
samples of a session alternate between `-q` and `-0.0`.

Sample times are in the companion `_ibl_wheel.timestamps` file. That file is
not collected: positions are the only primary series and there is no
auxiliary series.

## License

The AWS Open Data registry entry
(`https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/ibl-brain-wide-map.yaml`)
says: "Name: IBL Neuropixels Brainwide Map on AWS ... License: CC-BY 4.0 ...
ARN: arn:aws:s3:::ibl-brain-wide-map-public". `download.sh` re-fetches the
YAML on every run and fails unless it still contains `CC-BY 4.0` and the
bucket ARN. Attribute the International Brain Laboratory.

## Selection (discover.sh, run once on 2026-12-16, pinned in `sources.tsv`)

1. Anonymous ListObjectsV2 without delimiter, with keyset continuation
   tokens, over `data/<lab>/Subjects/` for the 12 labs. This listed 107,076
   keys in 4 minutes.
2. A session folder `data/<lab>/Subjects/<subject>/<date>/<nnn>/` is eligible
   when it has both of these:
   - exactly one top-level `alf/_ibl_wheel.position.<uuid>.npy`, the default
     revision. Files under `alf/#YYYY-MM-DD#/` revision folders are ignored,
     so two revisions of one session can never both be taken.
   - an `alf/probe00/` folder, which marks a Brain-Wide Map Neuropixels
     session with FPGA-extracted wheel data.

   This gives 444 eligible sessions out of 1,338 with a wheel file.
3. Subjects `CSH_ZAD_001` and `DY_008` are excluded entirely: the accepted
   `dandi_ibl_bwm_spike_amplitudes_f64` uses their DANDI:000409 sessions.
4. One session per subject: the earliest date, then the lowest session
   number.
5. 84 sessions are spread round-robin over the labs, with evenly spaced
   subjects within each lab. Labs with fewer eligible subjects give all of
   them:

   | lab | eligible subjects | taken |
   |---|---|---|
   | angelakilab | 14 | 8 |
   | churchlandlab | 11 | 8 |
   | churchlandlab_ucla | 21 | 8 |
   | cortexlab | 19 | 7 |
   | danlab | 8 | 7 |
   | hausserlab | 11 | 7 |
   | hoferlab | 5 | 5 |
   | mainenlab | 19 | 7 |
   | mrsicflogellab | 6 | 6 |
   | steinmetzlab | 9 | 7 |
   | wittenlab | 9 | 7 |
   | zadorlab | 7 | 7 |

   The selected files total 670,244,248 bytes. They range from 1.8 to
   25.4 MB, with a median of 7.5 MB (about 0.23 to 3.2 M values per session).

## Scripts

- `download.sh` runs the parser self-test, then checks the license YAML. It
  fetches each pinned key with `curl -fL -C -`, using retries and a
  stall-based speed limit (no `--max-time`). Each file must match the pinned
  size and the ETag response header. When the ETag is a single-part MD5 (46
  of the 84 files), the MD5 must match too. The NPY structure is then
  checked: `<f8`, C order, 1-D, payload = 8·N, all values finite. Re-runs
  skip complete files and resume partial ones.
- `build.sh` runs the self-test, then applies the keep rule below to each
  session. A session that passes has its NPY payload written verbatim to
  `samples/<id>/wheel_position_rad_f64/<lab>_<subject>_<date>_<nnn>.bin` and
  gets an index row. Sessions that fail are dropped whole, never repaired,
  and listed in `filtered/<id>/ingest_stats.json`. The build fails if fewer
  than 75% of sessions survive.
- `verify.sh` re-parses every NPY with an independent regex header parser
  and re-derives the keep/drop decision with `struct`. It byte-compares every
  sample with its payload and checks the index fields, SHA-256, min/max of
  the stored float64, duplicates, the dropped set, the manifest totals and
  that at least 10 labs are realized.

Keep rule, applied identically in build and verify:

- every value is finite
- at least 99.9% of values lie within 1e-6 tick of an integer multiple of q
- at least 99% of successive steps are exactly ±1 tick
- fewer than 1% of steps are 0 ticks or more than 1 tick
- at least 1,000 values, and the series is not constant

The rule rejects X1/X2 resolutions, resampled or interpolated traces, and
Bpod-extracted traces that differ from the FPGA ones.

## Width honesty

- IBL publishes this quantity only as the float64 radian ALF dataset. The
  bucket holds no integer tick-count file. The NPY is copied unchanged:
  nothing is divided by q, rounded or cast to an integer.
- The values are not whole numbers. Only the zeros are integral (about 3e-5
  of values in the two-session self-test).
- They do not survive a float32 round trip. On 64 KiB to 256 KiB range
  probes of one session per lab, 0.00% to 0.08% of values were
  float32-exact, essentially only `±0.0`. Two complete sessions: 2.6e-5.
  In the full realized build, 1.17e-5 of the 83.8 M values are
  float32-exact. That is exactly the integral fraction, so only the zeros
  survive, 980 of them `-0.0`. The per-session range is 1e-6 to 4.3e-5.
  `build.sh` records the per-session and total float32-exact and integral
  fractions in `ingest_stats.json` and the index.
- Disclosure: the values *are* integer encoder counts times the constant
  2π/4096. Every value is on the lattice in every probed session, and the
  on-lattice fraction is recorded. A strict reader may treat this as integer
  counts stored as float64. The recipe keeps the published artifact rather
  than inventing a local integer representation.

## Breadth (early Strict v2 run)

Probe data was 12 sessions × 32,752 values, one per lab.
`zlsim.py gate` returned verdict OK, with no clone. The nearest family is
`tr_train:gia_stress_s12_f64`: fdist 0.357, d_bf 1.77, c_top3 2.93. Next
come the NOAA CO-OPS water-level families (fdist 0.36 to 0.44). Depth-3
bruteforce best ratio was about 151 (top op `zl.tokenize_numeric_sorted`).
The data is very low entropy, about 1 bit per step.

## Scope

Realized build (2026-12-16): all 84 selected sessions passed the keep rule.
None were dropped. In every session 100% of steps are exactly ±1 tick, with
no 0-tick steps and no multi-tick steps. That makes 83,779,187 values and
670,233,496 bytes, with a median of 939,518 values per session. All 12 labs
and 84 distinct mice are covered. The
population is 444 eligible sessions from about 140 subjects; this recipe
takes one session per subject from about 60% of them, which keeps the
primary output near 670 MB, under the 1 GB cap.
