# DANDI:000678 online pupil diameter of head-fixed mice, float64

One sample = one behavioral session: the complete
`/acquisition/pupil_diameter/data` series of DANDI:000678 ("Pupil and
movement measurements during mouse auditory and visual discrimination",
Hulsey, Zumwalt, Mazzucato, McCormick, Jaramillo). Each value is the length in
pixels of the long axis of the ellipse fitted to the pupil on one frame of the
eye camera (about 29.5 Hz). The fit was computed online while a head-fixed
mouse performed a two-alternative visual/auditory discrimination task. Values
are native little-endian float64 and are written unchanged.

- Source: DANDI Archive dandiset 000678, published version `0.261020.0029`
  (DOI 10.48324/dandi.000678/0.261020.0029). 391 session NWB files from
  13 mice (12 to 84 sessions each), 8.11 GB.
- License: CC-BY-4.0. The version metadata says
  `"license": ["spdx:CC-BY-4.0"]` and access is `dandi:OpenAccess`; every
  asset record is `dandi:OpenAccess`. `download.sh` re-checks both on every
  run. The citation in `manifest.toml` is copied verbatim from the version's
  `citation` field.
- Output: 389 of the 391 sessions, 59,793,253 values = 478,346,024 bytes.
  The other two are failed-fit sessions whose trace is constant 0.0; they are
  pinned and excluded (see Selection). Sessions hold 39,448 to 429,391
  frames, i.e. about 22 minutes to 4 hours.
- Download: about 977 MB, all as HTTP byte ranges of the S3 blobs:
  3,479 HDF5 metadata blocks of 4 KiB (14.2 MB), 481,290,104 bytes of
  pupil_diameter data and the same amount of pupil_diameter timestamps.
  Whole files are never fetched (they would be 8.1 GB, mostly other series).

## Selection

Every session file of the version is downloaded and checked, so there is
no picking. Two sessions are excluded as degenerate, for a data reason: the
online pupil fit failed for (almost) the entire session, so the stored
trace is the failed-fit marker 0.0 throughout.

| session | asset id | rows | values equal to 0.0 |
|---|---|---|---|
| sub-BW046_ses-20211118T084349 | 68ede3e1-918f-4bde-8fad-afc5da7ad3c0 | 218,161 | 218,156 (6 distinct values) |
| sub-BW071_ses-20220717T143625 | 5a6d604f-7ed4-41f9-a830-8336a8ae8492 | 149,849 | 149,849 |

The exclusion is pinned by label and asset id in both `pupil.py` and
`verify_pupil.py`. Inventory, build and verify each re-confirm that both
traces are at least 99% exact +0.0, and verify checks that neither has a
sample file. Any other session that fails the value policy (for example
zero share above 0.20) stops the run; nothing is skipped silently. These
two were found by a full scan of all 391 downloaded spans. The other 389
have zero shares from 0 to 7.1% and at least 18,059 distinct finite
values.
`sessions.tsv` pins, per session: the order (path order), asset id, path,
subject, label, start time, blob id, file size, DANDI etag, sha2-256, N, and
the byte addresses of the data and timestamps datasets. The pins come from a
metadata walk of all 391 files on 2026-12-19 (7 to 11 blocks of 4 KiB per
file). Every one of the 391 files has the same layout: contiguous,
unfiltered `H5T_IEEE_F64LE` data and timestamps of equal shape, unit
`pixels`, conversion 1.0, the same description. `check-metadata` requires
the live listing (fetched in one request with `metadata=true`) to equal
`sessions.tsv`, including each asset's digests, blob URL, subject and
species.

## Decode

The parser is pure standard-library Python. `scripts/nwb_hdf5.py` is the
accepted strict HDF5 subset reader, copied unchanged (docstring edited) from
`dandi_000013_whisker_base_angle_f64`. `scripts/pupil.py` walks
`/ -> acquisition -> pupil_diameter` over cached 4 KiB blocks. When the
parser hits a block that is not cached yet, `download.sh` fetches it with
curl (8 parallel range requests, each checked for the exact Content-Range and
the pinned ETag) and runs the parser again. The walk requires:

- `pupil_diameter` with `neurodata_type == "TimeSeries"` and description
  exactly `Pixel length of the long axis of the pupil per frame calculated
  online during behavioral performance.`;
- `data` of shape (N,), contiguous (layout class 1), no filter pipeline,
  H5T_IEEE_F64LE, size 8 x N, unit `pixels`, `conversion` 1.0 and no nonzero
  `offset`;
- `timestamps` of shape (N,), contiguous, unfiltered, f64, unit `seconds`.

When a file is chunked, filtered or differs in any other way, the walk stops
with an error instead of guessing. None of the 391 does.

## Values, zeros and missing data

Values are kept exactly as recorded. Probe of 26 complete sessions (two per
subject, 4.1 M frames, 2026-12-19):

- no NaN, no Inf, no negative value, no sign bit set anywhere;
- exact `0.0` marks frames where the online fit failed (blinks, tracking
  loss): 0 to 1,704 frames per session, at most 1.1%. They are kept in
  place so every sample stays frame-aligned with its timestamps;
- every value lies on the 6-decimal lattice (`round(v, 6) == v`); only the
  zeros and a handful of others (0 to 0.04%) are float32-exact; 23,570 to
  152,645 distinct values per session, so float64 is the honest carrier
  (it is a decimal-in-double value as written by the acquisition software,
  not a widened integer or float32);
- consecutive exact repeats are about 2% of frames.

Realized over the 389 emitted sessions (build/verify, 59,793,253 values):
exactly one NaN (a quiet NaN in sub-BW046_ses-20211123T100740, kept as
stored and counted in `nan_count`); 70,104 failed-fit zeros in total, at most
7.08% of a session (more than in the probe); 18,059 to 220,247 distinct
finite values per session; all finite values on the 6-decimal lattice;
float32-exact values at most 7.08% per session, almost all of them the
zeros; overall range 0.0 to 220.575066 px.

Inventory, build and verify all stop on: +-Inf or a NaN other than the two
quiet patterns (a quiet NaN would be kept and counted), a negative value
(including -0.0), a value above 1000 px, a NaN share above 0.10, a zero share
above 0.20, fewer than 1000 distinct finite values, fewer than 99.9% of the
finite values on the 6-decimal lattice, or a duplicate sample. Index
`min`/`max` are over the finite stored values (so `min` is normally 0.0);
`median_positive`, `zero_count`, `nan_count`, `max_nan_run`,
`six_decimal_values` and `float32_exact_values` are recorded per sample.
`verify_pupil.py` checks the same policy with different code
(`struct.iter_unpack`, `math.isnan`/`isinf`/`copysign`, a per-NaN byte
comparison, a struct float32 round trip, a `"%.6f"` string round trip for the
lattice) and byte-compares every sample with its source span.

## Pixel scale (documented, not rescaled)

The unit is eye-camera pixels and the camera placement/zoom was not
identical across rigs and days: the per-session median of the nonzero
values ranges from about 26 px to 82 px in the probe (20.4 px to 89.3 px over
all 389 emitted sessions), and it can differ by
1.5x between two sessions of the same mouse (BW046: 43 px vs 66 px). No
calibration to millimetres is published with the files, so the values are
not rescaled. This is one quantity, one unit, one 6-decimal lattice and one
generation process (the same online ellipse fit); only the optical
magnification differs, which moves values within the same float exponent
range (session medians within 2^4 to 2^7).

## Time base

The timestamps are fetched only for validation and index fields; they are
not emitted. A full scan of all 391 downloaded timestamp spans gives a
median frame step of 32.9 to 33.9 ms (about 29.5 Hz) and 92.6 to 100% of
steps within 20 to 50 ms. Every out-of-band step is a dropped-frame step
(mostly about 67 ms), and no step is shorter than 32 ms. Three sessions
have one acquisition pause above 2 s (2.09 s, 2.65 s, and 26.78 s in the
3-hour session sub-BW059_ses-20220306T110232). Steps above 0.88 s make up
at most 0.25% of any session's time span. The checks are: finite, strictly
increasing, median step within [0.030, 0.040] s, at least 90% of steps
within [0.020, 0.050] s, and no step above 60 s. The thresholds were first
set from 26 probed sessions (98% in band, then a 2 s maximum step), and
both runs stopped on real dropped frames or pauses. They now come from the
full scan. The index records `first_time_s`, `last_time_s`,
`median_step_s`, `steps_in_band`, `long_steps` (> 0.2 s) and `max_step_s`.
The session series is not split at long steps and sessions are never joined.

## Homogeneity and excluded series

One lab pipeline, one task family, one quantity and unit (online pupil
long-axis, pixels), one frame clock and one NWB writer across 13 mice and
389 emitted sessions. Excluded: `post_hoc_pupil_diameter` (a sibling post-hoc
estimate of the same quantity; including it would be a clone series),
`pupil_area` (integer pixel counts widened to float64), `face_energy` and
`whisker_energy` (motion energy, different quantities), `running_speed`,
licks and rewards. None of them is fetched.

Note: two sessions of different mice (BW061 and BW062) share the start time
`20220713T100919` (two rigs run in parallel); their data differ
(300,796 vs 162,968 frames) and the duplicate-sample check covers this.

## Novelty (honest ranking)

New quantity in a known modality (behavioral video tracking).
`novelty.py --terms pupil pupillometry 000678` finds no recipe, registry,
downstream or downstream-registry match; the only ledger hit is this
candidate. The nearest local families are
`gazebase_eyelink1000_gaze_position_f64` (human gaze angles; its pupil
column is explicitly not emitted) and `dandi_000013_whisker_base_angle_f64`
(mouse whisker angle, full-mantissa doubles). Pupil length is a different
quantity with a different byte regime: 6-decimal lattice, strictly
non-negative, slow arousal dynamics with frame noise and exact-zero dropouts.
The binding test is the Strict v2 gate after the build; it has not been run
before download.

## Files

- `download.sh` runs the self-test, then the license and listing checks, then
  the metadata rounds, then the data and timestamps spans, then `inventory`
  (value policy, frame-clock checks, span SHA-256s).
- `build.sh` runs the self-test, then `check-metadata` and `meta-plan` from
  the cache, then `build`. `build` writes the samples,
  `index/.../samples.jsonl` and `filtered/.../ingest_stats.json`.
- `verify.sh` runs the self-test and then `verify_pupil.py`, which does its
  own HDF5 walk, re-applies the value and frame-clock policy, byte-compares
  the samples, recomputes every index field and checks the file set and the
  manifest counts.
- `scripts/selftest.py` builds a synthetic DANDI:000678-like HDF5 file byte
  by byte, with a decoy `post_hoc_pupil_diameter` sibling. Both decode paths
  must locate the same spans and agree on every statistic, and 19 corrupted
  variants must be rejected.
- `scripts/range_lib.sh` holds the curl helpers (`fetch_small`,
  `fetch_range`, `fetch_range_list`).
