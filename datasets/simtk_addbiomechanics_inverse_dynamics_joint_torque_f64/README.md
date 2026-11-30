# AddBiomechanics v1.0 No_Arm inverse-dynamics trial tensors (float64)

Human musculoskeletal inverse dynamics from the
[AddBiomechanics 1.0 core dataset](https://addbiomechanics.org/download_data.html)
(Stanford, CC BY 4.0). AddBiomechanics fits optical motion capture plus force
plates onto individually scaled OpenSim models with a physically consistent
optimization. This recipe keeps the Rajagopal 2015 model **without arms**
(23 DOFs) and, for each kept trial, copies two native float64 quantities of
the **DYNAMICS** processing pass:

| series | source field | content | units |
|---|---|---|---|
| `addb_dynamics_tau_f64` | `SubjectOnDiskProcessingPassFrame.tau` (4) | generalized forces: 17 joint torques plus pelvis root residuals | N·m (rotational), N (pelvis_tx/ty/tz) |
| `addb_dynamics_pos_f64` | `.pos` (1) | generalized coordinates | rad, m for pelvis_tx/ty/tz |

The pass frame also stores `.vel` (2) and `.acc` (3). They are not emitted,
because they are exact finite differences of `pos`:
`vel[t] == (pos[t] - pos[t-1]) / trial_timestep` bit for bit at every
position (with `vel[0] = 0`), and `acc[t] == (vel[t+1] - vel[t]) / dt` at
99.89% of positions (the exceptions are trial boundary frames). They are
duplicate views of `pos`. The build still checks that they are structurally
sound and finite.

Every sample is one trial segment as a row-major `[frames, 23]` little-endian
float64 matrix, in the fixed DOF order `pelvis_tilt, pelvis_list,
pelvis_rotation, pelvis_tx, pelvis_ty, pelvis_tz, hip_flexion_r,
hip_adduction_r, hip_rotation_r, knee_angle_r, ankle_angle_r,
subtalar_angle_r, mtp_angle_r, hip_flexion_l, hip_adduction_l,
hip_rotation_l, knee_angle_l, ankle_angle_l, subtalar_angle_l, mtp_angle_l,
lumbar_extension, lumbar_bending, lumbar_rotation`. The order was read from
the embedded OpenSim model; `knee_angle_*_beta` are constrained coordinates,
not DOFs. Frame rates differ by study (Hamner 100/120 Hz, Uhlrich 100 Hz,
Fregly 120 Hz, Han 250 Hz). Nothing is resampled; each index row records
`trial_timestep_s`.

## Scope (pinned)

- Source: one ZIP64 archive,
  `http://archive.simtk.org/addbiomechanics/addbiomechanics.zip`
  (417,665,422,113 bytes, Last-Modified 2025-04-02), containing 1,137
  subject `.b3d` files.
- Candidates: every non-empty No_Arm member of the six smallest-footprint
  studies: Falisse2017, Fregly2012, Hamner2013, Han2023, Tiziana2019
  (Lencioni) and Uhlrich2023. That is 110 members and 1,600 trials. The
  other nine studies are 1-145 GB each and are out of scope.
- Trial policy: the trial has exactly one processing pass of type `dynamics`
  (enum 1), found by type and not by position, and **every** frame has
  `missing_GRF_reason == notMissingGRF`. On flagged frames AddBiomechanics
  has no usable ground reaction force. The pelvis residual then absorbs body
  weight (pelvis_ty tau jumps to 0.7-20 kN in our probes, against a median
  per-trial peak pelvis residual force of about 25 N in kept trials), which
  is a different regime, so such trials are skipped whole and never cut.
- Result: 213 trials in 42 members, 182,272 frames
  (`expected_trials.tsv`; every scanned trial's decision is in
  `scan_trials.tsv`):

  | study | members | trials | frames | activities |
  |---|---|---|---|---|
  | Han2023 (GroundLink) | 22 | 96 | 141,360 | yoga warrior/tree, chair, idling, tennis, tai chi, squat, step, soccer kick |
  | Uhlrich2023 (OpenCap) | 9 | 76 | 29,752 | walking, drop jumps, squats, static standing |
  | Hamner2013 | 10 | 40 | 9,160 | overground running at 2-5 m/s |
  | Fregly2012 | 1 | 1 | 2,000 | treadmill gait |
  | Falisse2017, Tiziana2019 | 0 | 0 | 0 | no trial is GRF-valid on every frame (mostly flagged `manualReview`) |

- Output: 2 series × 213 samples × 33,538,048 bytes = 67,076,096 bytes
  (8,384,512 values). Median sample is 269 frames (6,187 values); the
  shortest is 15 frames.
- Download: 2,796,702,077 bytes (only the 42 members with kept trials).
  Inflated in memory only, 3.61 GB.

The AddBiomechanics trial segments are the source's own records:
AddBiomechanics splits long recordings into `*_segment_N` pieces of at most
2,000 frames. One trial segment is the natural record here.

Deviation from the screener note: the screener suggested dropping Han2023 for
the byte cap and keeping the other five studies. Under the strict GRF policy,
those five studies give only about 41k frames (Falisse and Tiziana none at
all), while Han2023 gives 141k clean frames. Downloading only members with
kept trials keeps the whole run at about 2.8 GB of downloads plus 0.13 GB of
samples, well under the 5 GB cap (output was 0.13 GB before `vel`/`acc`
were dropped; it is now 0.07 GB).

## Decode path (pure stdlib)

1. `download.sh`: re-checks the license page text and the archive size. Then,
   for each `members.tsv` row, it makes HTTP range GETs of the exact local
   header plus DEFLATE stream (append-resume, 206 plus Content-Range checked,
   stall-based speed limit), inflates in memory, and checks CRC32, the
   uncompressed size, and a B3D header with `num_dofs == 23`.
2. `build.sh` → `scripts/build_b3d.py`: inflates each member in memory and
   reads the B3D layout (`int64` header length H, protobuf
   `SubjectOnDiskHeader`, then frames). Each frame is the raw-sensor frame
   followed by one pass frame per trial pass, so the stride is
   `raw_frame_size + n_trial_passes * pass_frame_size`; the pass count is
   per trial (some Uhlrich trials have no dynamics pass). The script checks
   that the summed stride × trial_length equals the body length. It walks
   each DYNAMICS pass-frame message tag by tag and requires fields 1-4 to occur
   once as packed runs of exactly 23 doubles, all finite. It copies the bytes
   of fields 1 (pos) and 4 (tau) only. Schema:
   nimblephysics `dart/proto/SubjectOnDisk.proto`; frame I/O:
   `dart/biomechanics/SubjectOnDisk.cpp`.
3. `verify.sh` → `scripts/verify_b3d.py`: a separate decode-to-dict protobuf
   parser re-derives every sample. It byte-compares the samples, checks index
   rows (stored-f64 min/max, sha256, shape, timestep), confirms the kept
   trials equal `expected_trials.tsv`, rejects non-finite values, constant
   samples and series with ≥ 11 constant DOF columns, and checks the
   manifest totals.
4. `discover.sh` (maintainer tool, about 88 MB of probes) re-derives
   `members.tsv` / `expected_trials.tsv` from the ZIP64 central directory and
   B3D header prefixes.

The parser was self-tested on a synthetic B3D with the dynamics pass at
positions 0, 1, 2 and 3, per-trial pass counts of 2-4, a trial without a
dynamics pass, and a GRF-flagged trial. All values came from the right
pass/field/trial/frame. It was also checked against real members (Hamner
subject10 body = 8,437,440 B exactly, Uhlrich subject2).

## Caveats

- `pos` interleaves metres (columns 3-5) with radians. `tau`
  interleaves N (columns 3-5) with N·m. This is the model's native
  generalized-coordinate vector, not a mix of sources.
- `mtp_angle_r/l` (columns 12 and 19) are locked in this model. In `pos`
  they hold a near-constant per-subject offset within ±0.04 rad, and their
  `tau` stays under 3.2 N·m. They are kept as published.
- Residuals: the trial filter uses only the source's own per-frame GRF flag,
  with no magnitude threshold. Nine Uhlrich2023 walking trials (subject6
  walking1-3/walkingTS1-3, subject9 walkingTS1-3, about 1,250 frames, 0.7%)
  pass that flag but carry pelvis root residual forces of 2.1-3.3 kN. One
  Hamner2013 trial (subject17 run500) has a pelvis residual moment of up to
  2.4 kN·m. Elsewhere the per-trial peak pelvis residual force has a median
  of about 25 N. These trials are kept as published, not filtered by
  threshold.
- Boundary frames: the first and last frame of every trial have all-zero
  `tau` (426 frames, 0.23% of `tau` values). These are the source's boundary
  frames, where no finite-difference acceleration exists; they are kept as
  published.
- Torque spikes: two trials carry joint-torque spikes above 1 kN·m. Hamner2013
  subject17 `run500_segment_0` reaches about 1.93 kN·m on hip_flexion_r (and
  1.34 kN·m on hip_adduction_r), and Han2023 s001_split3
  `20220513_tennisgroundstroke_1_segment_0` reaches about 1.69 kN·m on
  lumbar_bending. Pelvis root residual moments (columns 0-2) also exceed
  1 kN·m in five trials (up to 2.42 kN·m in Hamner subject17 run500; also
  Hamner subject17 run400, Fregly 5GC, Han s001_split3 tennis groundstroke,
  Han s006_split3 warrior1_2). All are kept as published, with no magnitude
  filter.
- Uhlrich `static*` trials (standing still) pass the policy and are kept as
  published.
- Han2023 supplies 78% of the frames.

## License and attribution

The download page states: "Below are (currently) the world's largest datasets
of physically validated human motion, available for free under a Creative
Commons BY 4.0 license." It lists this ZIP as the AddBiomechanics 1.0 core
download. The ZIP holds no per-study LICENSE.txt; those belong to the
separate user-upload snapshots. Please cite:

- Werling K, Kaneda J, Tan A, et al. *AddBiomechanics Dataset: Capturing the
  Physics of Human Motion at Scale.* arXiv:2406.18537, 2024.
- Source studies, as listed in the AddBiomechanics source table:
  - Han et al. 2023 (GroundLink, ground reaction dynamics dataset)
  - Uhlrich et al. 2023 (OpenCap)
  - Hamner & Delp 2013 (running muscle contributions)
  - Fregly et al. 2012 (Grand Challenge competition to predict in vivo knee
    loads)

Subject sex, height, mass, age and free-text notes in the B3D headers are not
emitted.
