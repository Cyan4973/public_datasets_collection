# AddBiomechanics inverse-dynamics joint torque float64 development

## Outcome

Accepted `simtk_addbiomechanics_inverse_dynamics_joint_torque_f64` from the AddBiomechanics 1.0 High Quality Core dataset (Stanford, SimTK archive).

This is the first family in the corpus holding human musculoskeletal inverse dynamics. It contains per-frame generalized forces (17 joint torques plus 6 pelvis root residuals) and the matching generalized coordinates of the Rajagopal 2015 OpenSim model without arms (23 DOFs). It differs from:
- the accepted Fukuchi marker and force-plate recipes, which hold raw mocap signals;
- `robomimic_v15_mujoco_sim_states_f64`, which holds simulated robot joint states.

The first build emitted four series. The judge asked for a repair because `vel` equals the backward difference of `pos` bit for bit, and `acc` is the forward difference of `vel` at 99.89% of positions. The repaired recipe emits only `tau` and `pos`.

## Source and rights

- Source: `http://archive.simtk.org/addbiomechanics/addbiomechanics.zip`
  - 417,665,422,113-byte ZIP64, Last-Modified 2025-04-02
  - 1,137 subject `.b3d` members
- Fetched: 42 pinned No_Arm members, by exact byte range of the local header plus the DEFLATE stream.
  - 2,796,702,077 bytes; 3,610,607,024 bytes once inflated, in memory only.
  - Each member is pinned by ZIP CRC32 and by compressed and uncompressed size.
- License: CC BY 4.0.
  - The official download page says the datasets are "available for free under a Creative Commons BY 4.0 license".
  - It lists "all the joint positions, velocities, and accelerations over time ... and all joint torques".
  - It gives this ZIP as the 1.0 core download.
  - `download.sh` re-checks the license string and the archive URL on every run.
- Citation:
  - Werling et al., arXiv:2406.18537 (2024).
  - Source studies: Han et al. 2023 (GroundLink), Uhlrich et al. 2023 (OpenCap), Hamner & Delp 2013, Fregly et al. 2012.
- Personal data: the subjects are anonymized participants of published studies. Header sex, height and mass are never emitted.

## Shape and conversion

- Natural record: one AddBiomechanics trial segment. The source splits long recordings into segments of at most 2,000 frames.
- Sample: one row-major `[frames, 23]` little-endian float64 matrix per segment and quantity, in fixed DOF order (pelvis tilt/list/rotation/tx/ty/tz, right leg, left leg, lumbar).
- Decode path:
  - B3D header: int64 length, then a protobuf `SubjectOnDiskHeader`, then fixed-stride frames.
  - Frame stride: `raw_frame_size + n_trial_passes * pass_frame_size`, checked against the body length for every member.
  - The DYNAMICS pass is found by its type enum (1), never by position.
  - Field numbers match nimblephysics `SubjectOnDisk.proto`: `pos=1`, `vel=2`, `acc=3`, `tau=4`.
  - Fields 1-4 must each be one packed run of 23 finite doubles; only 1 and 4 are written, byte-for-byte.
- Trial policy:
  - Keep a trial only if every frame has `missing_GRF_reason == notMissingGRF` (the source's own flag).
  - Skip whole trials otherwise; never cut them.
  - Of 1,600 scanned trials in 110 candidate members: 213 kept, 53 without a dynamics pass, 1,334 with flagged frames.
  - Falisse2017 and Tiziana2019 yield no kept trials.
- Frame rates (Hamner 100/120 Hz, Uhlrich 100 Hz, Fregly 120 Hz, Han 250 Hz) are native, not resampled, and each index row records `trial_timestep_s`.
- Documented caveats:
  - Unit mix inside the native vector: m and rad in `pos`, N and N·m in `tau`.
  - Locked mtp columns.
  - All-zero `tau` on the first and last frame of each trial (426 rows, 0.23%).
  - Isolated torque spikes above 1 kN·m.
  - Nine Uhlrich walking trials with pelvis residual forces of 2-3 kN.
  - Han2023 supplies 78% of frames.

## Accepted output

- Members downloaded: 42
  - Han2023: 22
  - Uhlrich2023: 9
  - Hamner2013: 10
  - Fregly2012: 1
- Trials kept: 213, 182,272 frames
  - Han2023: 96
  - Uhlrich2023: 76
  - Hamner2013: 40
  - Fregly2012: 1
- Series: `addb_dynamics_tau_f64`, `addb_dynamics_pos_f64`
- Primary samples: 426 (213 per series)
- Primary values: 8,384,512 (4,192,256 per series)
- Primary bytes: 67,076,096 (33,538,048 per series)
- Minimum sample: 345 values (15 frames)
- Median sample: 6,187 values (269 frames)
- Maximum sample: 46,000 values (2,000 frames)
- Aggregate SHA-256 (samples concatenated in sorted path order):
  - tau: `870f6b32bf102aa680e3535858cffb45c14be3d2586ee902fa05b1ff08fe1520`
  - pos: `a9fac0c9edf147e431b5ff2af98b0fb043ec4aa188809ab941c2700d8a2e4272`
- Measured breadth (zlsim): OK
  - tau nearest: `mace_mp_foundation_model_weights_f64`, distance 0.1053
  - pos nearest: downstream `glove_50d`, distance 0.0654

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** the judge ran `verify.sh`: exit 0, `verify_ok trials=213 index_rows=426`. It independently re-derives and byte-compares every sample.
- **Downloaded file versions:** `download.sh` mtime (14:01) predates the driver's successful download run (14:02-14:15), and every member was CRC-validated. `build.sh` and the build/verify Python are network-free.
- **Proto mapping:** the judge fetched nimblephysics `dart/proto/SubjectOnDisk.proto`. The pass-frame fields, the pass-type enum, the trial-header fields and the subject-header fields all match the parser.
- **Bytes:**
  - Values with the low 29 mantissa bits zero are exactly the 0.0 values, so these are genuine float64, not widened float32.
  - Exponents and ranges are physiological, and `float_format=ieee754` in manifest and index.
  - No duplicate sample hashes.
  - `pos` has no duplicate frame rows across 182,272 frames, so segments do not overlap.
  - The only repeated `tau` row is the all-zero boundary row.
  - Spike frames (any joint |tau| > 500 N·m): 45 of 182,272 (0.025%).
  - Distinct-value fraction is ≥ 0.87 per sample.
- **Scope:**
  - `scan_trials.tsv` tallies to 1,600 trials in 110 members, with 213 keep / 53 no dynamics / 1,334 flagged.
  - `expected_trials.tsv` has 213 rows and `members.tsv` has 42.
- **Rights:** the judge fetched the download page and confirmed that the CC BY 4.0 statement names joint positions and joint torques and lists the exact ZIP.
- **Novelty:** `novelty.py` URL and term searches match only this candidate; the "b3d" hit on an IMOS recipe is unrelated. Type, instrument and archive buckets are empty. Labelled `new_quantity`.
