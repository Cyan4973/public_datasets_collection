# DANDI:000013 whisker base-angle float64 development

## Outcome

Accepted `dandi_000013_whisker_base_angle_f64` from the immutable published
DANDI:000013 version `0.220126.2143` (Hires, Gutnisky, Yu, O'Connor, Svoboda;
eLife 2015, "Low-noise encoding of active touch by layer 4 in the
somatosensory cortex").

The family holds rodent vibrissa kinematics: the angle of a mouse whisker at
its base relative to the mediolateral axis, tracked from 1 kHz high-speed
video. The mice were head-fixed and performing active pole localization. This
is a new quantity in the behavioral-kinematics modality. The nearest local
kinematics families are eye gaze (`gazebase_eyelink1000_gaze_position_f64`),
mocap markers and vehicle poses. None of them holds whisker kinematics, and
the downstream corpus has no match. The other accepted DANDI recipes are
different dandisets holding electrophysiology or imaging.

## Source and rights

- Source: DANDI Archive dandiset 000013, version `0.220126.2143`
  (DOI 10.48324/dandi.000013/0.220126.2143), published 2022-01-26.
- Files: 52 session NWB 2.x HDF5 files (`*_behavior+icephys[+ogen].nwb`)
  from 23 mice, sessions 2010-02-19 to 2014-12-22, 11,408,735,292 bytes in
  total.
- Fetched: about 486 MB of S3 byte ranges. That is 424 × 64 KiB HDF5
  metadata blocks (27.8 MB), 229,084,368 bytes of `theta_at_base/data` and
  229,084,368 bytes of `theta_at_base/timestamps`. Whole files are never
  fetched.
- Pins: per asset, `sessions.tsv` pins the asset id, path, blob, size, DANDI
  etag, sha2-256, N, and the data and timestamps addresses. Every range
  response must carry the pinned Content-Range total and ETag.
- License: CC BY 4.0. The version metadata declares
  `"license": ["spdx:CC-BY-4.0"]` with access `dandi:OpenAccess`, and every
  asset record is OpenAccess. `download.sh` re-checks both on every run. The
  citation is preserved verbatim in the manifest.

## Shape and conversion

Each natural record is one behavior session's
`/acquisition/behavior/theta_at_base/data`. The NWB writer stored the
session's trials concatenated as one TimeSeries: 5,978 trials in total, of
4,500, 4,501, 5,000 or 5,001 frames each. That stored series is the sample;
the recipe neither splits nor joins sessions.

The dataset is contiguous, unfiltered H5T_IEEE_F64LE with unit `(degree)`,
conversion 1.0 and no offset. The exact span `[addr, addr + 8N)` is written
unchanged. A pure-stdlib strict HDF5 reader walks the file: it is the accepted
reader, identical to the `dandi_001201` copy apart from its docstring. The
walk checks `neurodata_type` (BehavioralTimeSeries/TimeSeries) and the exact
NWB description, and stops on any chunked or filtered layout. The resolved
addresses equal the LINDI reference offsets for all 52 files.

Missing values: tracking dropouts are kept as NaN, in place, so every sample
stays frame-aligned. Only the bit pattern `0xFFF8000000000000` is allowed.
Build and verify both stop on ±Inf, a finite angle beyond ±180°, a NaN share
above 10%, fewer than 1000 distinct values, or a duplicate sample.

Timestamps are fetched only for validation and index fields; they are never
emitted. Every step is either exactly 1 ms or a trial gap of 0.69–1,046 s,
with 0 irregular steps.

Excluded: `theta_filt` (band-passed), the Hilbert products (`set_point`,
`amplitude`, `phase`), `delta_kappa`, `distance_to_pole`, the
touch/lick/pole flags, `CurrentClampSeries` and `SpikeTrain`.

## Accepted output

- Primary samples: 52 (one per session, every asset of the version)
- Subjects: 23 mice
- Primary values: 28,635,546
- Primary bytes: 229,084,368
- Minimum sample: 95,000 values
- Median sample: 497,550.5 values
- Maximum sample: 1,510,302 values
- Finite range: −113.14° to +105.43°
- NaN dropouts: 37,805 (0.132%), present in 33 of the 52 sessions; the
  maximum per session is 3.43% (`sub-anm106213_ses-20100822`, longest run
  3,894 frames)
- float32-exact finite values: 0
- Trials: 5,978; irregular timestamp steps: 0
- Aggregate SHA-256:
  `631773c76fdab77f50358b652aafc4882f59a2adf19f4de4a4670e673bad2b72`
- Breadth (zlsim, driver-measured): OK. The nearest family is
  `noaa_stofs2d_glo_adcirc_station_water_level_f64` at feature distance
  0.0653 with compression loss 0.035, both outside the 0.05/0.03 redundancy
  thresholds.

## Judge checks

- **Mechanics:** `python3 tools/autocollect/gate.py
  staging/dandi_000013_whisker_base_angle_f64` passed with no warnings.
- **Reproducibility:** I re-ran `bash verify.sh`; it succeeded with 52
  samples and aggregate `631773c7…2b72`.
  - `verify_whisker.py` is independent of the build code. It re-walks the
    HDF5 layout and re-applies the value policy with a different method
    (`struct.iter_unpack`, `math.isnan`, a per-NaN byte compare). It then
    byte-compares every sample with its source span.
  - `build.sh` and `verify.sh` use only cached local files; no network calls.
  - The download log (14:18) is newer than the last script edit (13:49) and
    records 528 range fetches, which matches 424 metadata blocks plus 104
    spans.
- **Bytes:** I decoded 7 samples across 2010–2014 with `struct`.
  - Values are smooth angle traces: median per-frame |Δ| is 0.05–0.13°, the
    99th percentile 1.2–2.1°. That is whisking-scale motion at 1 kHz.
  - Mantissas are full and distinct values are close to N. There is no
    lattice, so the float64 width is honest.
  - Rare tracker artifacts appear: held-value runs (longest 747 frames) and a
    few ±80–177° single-frame jumps in 3 sessions. They are genuine source
    content and a small share of frames.
- **Independence:** no aligned 1000-value block repeats across samples.
  Within each subject (48 pairs, including every same-day `obj-` pair), the
  value sets share 0 values. The sessions are independent recordings, not
  shared video.
- **Rights:** I fetched the version metadata live. It reports
  `['spdx:CC-BY-4.0']` and `['dandi:OpenAccess']`. No script holds
  credentials, and there is no personal data (laboratory mice).
- **Novelty:** `novelty.py --url https://dandiarchive.org/dandiset/000013
  --terms whisker vibrissa theta_at_base Gutnisky` matched only the candidate
  itself, with no registry or downstream hits. `--type whisker_kinematics
  --instrument janelia_whisker_tracker_highspeed_video --archive
  dandiarchive.org/dandiset/000013` returned 0/0/0. The vocabulary has no
  vibrissa kinematics.
- **Sample boundary:** I accepted the stored session TimeSeries as the
  natural record. The trials were concatenated upstream, not by the recipe.
  Each trial is already above the 1,000-value median floor, so the session
  boundary does not game the floor, and splitting at trial gaps would be
  preparation rather than collection.
