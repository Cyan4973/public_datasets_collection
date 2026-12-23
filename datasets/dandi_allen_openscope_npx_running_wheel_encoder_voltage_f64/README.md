# Allen OpenScope Neuropixels running-wheel encoder signal voltage, float64

One sample = one recording session: the complete
`/acquisition/running_wheel_signal_voltage[_new]/data` series of one
session-level NWB file from the Allen Institute OpenScope Neuropixels
platform. Each value is the raw analog output voltage of the absolute
(single-turn) rotary encoder on the head-fixed mouse's running wheel, as
sampled by the rig's NI DAQ on the ~60 Hz stimulus-frame clock. As the wheel
turns, the value ramps across about 0.01-4.99 V and wraps once per revolution.
It runs backward when the wheel turns backward and stays flat with one-code
jitter while the mouse is still. Values are native little-endian float64
and are written unchanged.

- Sources (both CC-BY-4.0, `dandi:OpenAccess`):
  - DANDI:000253 "Allen Institute Openscope - Global/Local Oddball project",
    published version `0.240923.1441`. 98 assets, 14 mice. Per session one
    `*_ogen.nwb` (behavior, stimulus and optogenetics acquisition, 2.15-2.86 GB)
    and six `*_probe-N_ecephys.nwb` LFP files (no wheel data, not used).
  - DANDI:001191 "Allen Institute Openscope - Loop project", published
    version `0.260624.2038`. 14 assets, one `*_ecephys.nwb` per mouse
    (10.9-18.2 GB). The series carries a `_new` suffix.
- License: both version metadata records say `"license": ["spdx:CC-BY-4.0"]`
  and access is `dandi:OpenAccess`; every used asset record is
  `dandi:OpenAccess`. `download.sh` re-checks this on every run. Both
  citations in `manifest.toml` are copied verbatim from the versions'
  `citation` fields.
- Output: all 28 sessions, 11,989,080 values = 95,912,640 bytes.
  - 000253: sub-621890 has 401,280 frames, the other 13 sessions 414,120
    each.
  - 001191: 443,160 frames per session.
  - That is 1.86-2.05 h of ~60 Hz frames per session.
- Download: about 193 MB, all as HTTP byte ranges of the S3 blobs:
  - 333 HDF5 metadata blocks of 4 KiB (1.4 MB);
  - 95,912,640 bytes of signal-voltage data;
  - the same amount of rotation timestamps, for validation only.

  Whole files are never fetched (279 GB in total).

## Selection

All 14 `*_ogen.nwb` files of 000253 and all 14 files of 001191, in
(dandiset, path) order. There is no picking. `sessions.tsv` pins, per
session:

- the dandiset, version, asset id, path, subject, session id and label;
- the series names, blob id, file size, DANDI etag and sha2-256;
- N, and the byte addresses of the data and timestamps datasets.

The pins come from a metadata walk of all 28 files on 2026-12-23 (5 to 27
blocks of 4 KiB per file). They agree with the offsets the candidate scout
read from the neurosift LINDI index (000253 data at 4,981,096 / 3,312,960 B,
sub-621890 at 4,827,016 / 3,210,240 B; 001191 at 5,328,976 / 3,545,280 B).
They were re-derived from the HDF5 itself, not copied.

`check-metadata` requires the following of the live listings, each fetched in
one request with `metadata=true`:

- they equal `sessions.tsv`, including each asset's digests, blob URL,
  subject, species and session identifier;
- the 84 other 000253 assets are all `*_probe-N_ecephys.nwb`.

Other OpenScope Neuropixels dandisets were deliberately not added: their wheel
voltage is a different regime. According to the candidate scout's probes, 001196, 001417 and 001568 use a dyadic
5/8192 lattice that is 100% float32-exact, and 001637 and 001768 hold
interpolated, off-lattice values. The same series in the Allen Visual Coding
Neuropixels release (DANDI:000021) is not used, because that dandiset already
feeds `dandi_000021_allen_npx_unit_spike_times_f64`.

## Decode

The parser is pure standard-library Python. `scripts/nwb_hdf5.py` is the
accepted strict HDF5 subset reader, copied unchanged (docstring edited) from
`dandi_000678_mouse_pupil_diameter_f64`. `scripts/wheel.py` walks
`/ -> acquisition -> running_wheel_signal_voltage[_new]` over cached 4 KiB
blocks. When the parser hits a block that is not cached yet, `download.sh`
fetches it with curl and runs the parser again. It uses 8 parallel range
requests, each checked for the exact Content-Range and the pinned ETag. The
walk requires:

- the series group with `neurodata_type == "TimeSeries"`, description
  `no description` (as written by the Allen pipeline), and exactly the
  members `data` and `timestamps`;
- `data` of shape (N,), contiguous (layout class 1), no filter pipeline,
  H5T_IEEE_F64LE, size 8 x N, unit `V`, `conversion` 1.0, `offset` 0.0,
  `resolution` -1.0;
- `timestamps` a soft link (symbol-table cache type 2) whose target is
  exactly `/acquisition/raw_running_wheel_rotation[_new]/timestamps`. That
  target is a contiguous, unfiltered f64 (N,) dataset in seconds.

When a file is chunked, filtered or differs in any other way, the walk stops
with an error instead of guessing. None of the 28 does.

## Values

Values are kept exactly as recorded. Realized over all 28 built sessions
(2026-12-23 build):

- no NaN, no Inf, no negative value; range 0.00718-4.99191 V;
- every distinct value v satisfies v / 0.0012903775 = k + 0.5622021 for an
  integer code k (lattice tolerance 1e-3 codes; codes 5-3,868). It is an
  affine ADC lattice with a non-dyadic step, so only 0.14-0.78% of the values
  are float32-exact. Float64 is the honest carrier: it is the archive's
  native dtype, and a float32 rewrite would not be lossless;
- 3,265-3,861 distinct values per session, top-value share at most 1.22%
  (well under the 80% fill guard; no session is mostly stationary);
- consecutive exact repeats are 0.1-18.2% of frames, and wraps (|dv| > 2.5 V)
  number 2-9,385 per session, depending on how much the mouse ran (the
  low-wrap sessions still sweep the range by back-and-forth movement);
- frame steps have median ~16.68 ms; 242 longer steps (dropped frames, at most
  78.8 ms) across all sessions;
- zlib level 6 ratio 2.4x-9.4x per session.
- Strict v2 (2026-12-23): verdict STRONG, not redundant; nearest neighbour
  usgs_nwis_water_temperature_daily at fdist 0.704; the IBL wheel and MOIS
  load-cell families are not among the 10 nearest; best bruteforce ratio
  12.30 vs production 10.59 (gap -12.3%).

Inventory, build and verify all stop on:

- a NaN or +-Inf, a negative value (including -0.0), or a value above 5 V;
- a value off the lattice by more than 1e-3 codes;
- fewer than 256 distinct values, or one value holding more than 80% of a
  session (stationary-session fill guard);
- more than 10% float32-exact values;
- a duplicate sample.

`inventory` lists every failing session before it stops. The index records
`min`/`max` (from the stored float64), `code_min`/`code_max`,
`distinct_values`, `top_value`/`top_count`, `float32_exact_values`,
`repeated_consecutive_values` and `wraps`.

`verify_wheel.py` checks the same policy with different code: `struct.iter_unpack`,
`math.isfinite`/`copysign`, a struct float32 round trip, and a lattice test
that infers each file's ADC step from its smallest gap between distinct
values. The inferred step must equal 0.0012903775 to 1e-6 relative. Every
value must be an integer number of steps above the minimum, and the minimum
must sit on the common phase 0.5622021. The verifier also byte-compares
every sample with its source span.

## Time base

The rotation timestamps (the target of the soft link) are fetched only for
validation and index fields; they are not emitted. Probe: mean frame step
16.680-16.685 ms (about 59.95 Hz, the stimulus-frame clock) in all 28
sessions, and a few dropped-frame steps of 25-51 ms. The checks are:
finite, strictly increasing, and median step within [0.0160, 0.0175] s.
The index records `first_time_s`, `last_time_s`, `median_step_s`,
`long_steps` (> 25 ms) and `max_step_s`.

## Homogeneity and excluded series

The recipe has one rig family and one pipeline: the Allen Institute
OpenScope Neuropixels platform, its NI DAQ and the Allen NWB writer. It
covers one quantity and unit (encoder output, V), one ADC lattice with the
same step and phase in every session, and one ~60 Hz frame clock, across 28
mice in two projects. Excluded and never fetched:

- `running_wheel_supply_voltage[_new]`, the near-constant 5 V encoder
  supply rail;
- `raw_running_wheel_rotation[_new]/data`, a derived rotation series;
- running speed, eye tracking, and the 000253 LFP files.

## Novelty (honest ranking)

The novelty kind is a new quantity in a known modality (behavioral
sensors). `novelty.py --terms openscope running_wheel wheel_signal
encoder_voltage` finds no recipe, registry entry or downstream family for
this series or for these dandisets. The only hits are the unrelated OpenScope
calcium recipes (`dandi_001461_openscope_texture_l0_events_f32` accepted,
`dandi_000488` rejected).

The nearest local family is `ibl_bwm_wheel_encoder_position_rad_f64`. It is
an unwrapped cumulative quadrature-tick wheel position in radians, so
the process, representation and byte statistics all differ from this wrapping
0-5 V analog voltage on a non-dyadic ADC lattice. Other lattice-valued f64
families (for example the MOIS load-cell candidate) are the most likely byte
neighbours. The binding test is the Strict v2 gate after the build; it has
not been run before download.

## Files

- `download.sh` runs the self-test, the license and listing checks, the
  metadata rounds, the data and timestamps spans, and then `inventory`
  (value policy, frame-clock checks, span SHA-256s).
- `build.sh` runs the self-test, then `check-metadata` and `meta-plan` from
  the cache, then `build`. `build` writes the samples,
  `index/.../samples.jsonl` and `filtered/.../ingest_stats.json`.
- `verify.sh` runs the self-test and then `verify_wheel.py`. That script does
  its own HDF5 walk, re-applies the value and frame-clock policy,
  byte-compares the samples, recomputes every index field and checks the
  file set and the manifest counts.
- `scripts/selftest.py` builds a synthetic OpenScope-like HDF5 file byte by
  byte. The file has the soft-linked timestamps and a decoy supply-voltage
  sibling, and both name pairs (with and without `_new`) are tested. Both
  decode paths must locate the same spans and agree on every statistic, and
  25 corrupted variants must be rejected.
- `scripts/range_lib.sh` holds the curl helpers (`fetch_small`,
  `fetch_range`, `fetch_range_list`).
