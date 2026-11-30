# robomimic v1.5 MuJoCo simulator-state float64 development

## Outcome

Accepted `robomimic_v15_mujoco_sim_states_f64` from the official robomimic
dataset repository on Hugging Face.

Each sample is one human-teleoperated demonstration's `data/demo_<i>/states`
matrix. That matrix is the flattened MuJoCo `MjSimState` `[time, qpos, qvel]`
recorded at every 20 Hz control step of a robosuite v1.5 Franka Panda task. It
is emitted exactly as the producer stored it, as IEEE-754 float64. This is the
corpus's first physics-simulator state of an articulated robot plus free
bodies. Pose and quaternion trajectory families already exist at 64 bits
(TUM RGB-D ground truth, MRO spacecraft attitude), so the novelty is a new
quantity, not a new modality.

## Source and rights

- Source: Hugging Face `robomimic/robomimic_datasets`, pinned at commit
  `74fa018461f479cd9fd15b924a16103012096203` (lastModified 2025-04-13).
- Files: `v1.5/{lift,can,square}/{ph,mh}/demo_v15.hdf5` and
  `v1.5/tool_hang/ph/demo_v15.hdf5`.
  - 7 files, 528,264,649 bytes.
  - Size and sha256 (the HF LFS oid) of each file are pinned in `files.tsv`.
- License: MIT.
  - The dataset card at the pinned commit (sha256-pinned) has front matter
    `license: mit`, followed by "This repository contains some of the
    datasets released with the robomimic framework."
  - The HF API record at that commit shows `cardData.license = mit`, tag
    `license:mit`, `gated = false`, `private = false`, author `robomimic`.
  - The robomimic GitHub LICENSE (MIT, Stanford Vision and Learning Lab,
    commit `d309eaec`) is quoted as corroboration only.
- Citation: Mandlekar et al., CoRL 2021, arXiv:2108.03298.

## Shape and conversion

- **Decoding.** A pure-stdlib HDF5 walker reads each file. It handles
  superblock v0, v1 object headers with continuations, symbol-table
  B-tree/SNOD groups, and GCOL vlen-string attributes.
- **File-level checks.** `env_args` must give the expected task,
  `env_version 1.5.0`, `robots [Panda]` and `control_freq 20`, and the file
  must hold the expected demo count.
- **Per-demo checks.** `states` must be IEEE f64 LE with shape (T, D_task),
  CONTIGUOUS and with no filter pipeline. T must equal `num_samples` and the
  number of `actions` rows, and the sum of T must equal `/data total`.
- **Value checks.** Time must start at 0.0 and increase strictly. NaN, inf
  and |x| ≥ 1e6 are fatal.
- **Output.** The stored bytes are copied unchanged, row-major T x D, one
  sample per demonstration.
- **Series.** There is one primary series per task, because the state layout
  differs:
  - Lift: D=32 (cube).
  - PickPlaceCan: D=71 (milk, bread, cereal, can).
  - NutAssemblySquare: D=45 (square nut, round nut).
  - ToolHang: D=58 (stand, frame, tool).
- **PH and MH.** Each task's PH and MH demos share a series only after the
  build asserts identical D and env settings. In can/mh and square/mh, 50 demos
  each (`demo_0`..) are sha256-identical to PH demos and are dropped. Lift has
  no such duplicates.
- **Excluded.** MG (machine-generated rollouts), `paired`, two-arm
  `transport`, `low_dim_v15.hdf5`, and every non-states member of each demo.
  There are no auxiliary series.

## Accepted output

| series | D | samples | values | bytes | median values (min..max) | exact zeros |
|---|---|---|---|---|---|---|
| lift_states_f64 | 32 | 500 (200 ph + 300 mh) | 1,305,376 | 10,443,008 | 2,016 (1,152..10,016) | 4.50% |
| can_states_f64 | 71 | 450 (200 ph + 250 mh) | 5,674,391 | 45,395,128 | 9,975.5 (5,822..74,550) | 0.36% |
| square_states_f64 | 45 | 450 (200 ph + 250 mh) | 4,643,460 | 37,147,680 | 8,527.5 (4,815..47,295) | 2.54% |
| tool_hang_states_f64 | 58 | 200 (ph) | 5,565,796 | 44,526,368 | 27,202 (19,256..43,152) | 0.12% |

- Total: 1,600 samples, 17,189,023 values, 137,512,184 bytes. The overall
  gate median is 8,100 values.
- Source steps:
  - lift: ph 9,666, mh 31,127
  - can: ph 23,207, mh 62,756
  - square: ph 30,154, mh 80,731
  - tool_hang: ph 95,962
- Realized dt range: 0.04999999999997229 to 0.05000000000006111 s.
- float32-exact fractions: lift 4.50%, can 0.45%, square 3.03%,
  tool_hang 0.13%. These are almost entirely exact zeros.
- No column is zero in every sample of any series.

Known low-entropy structure, all native and kept:

- The time ramp.
- The all-zero velocities of the reset row.
- Deterministic parked-object dynamics:
  - In square, the unused round nut's 13 columns are identical across all
    450 demos for steps 0-47 (6.3% of the series).
  - In can, three unused objects spawn at (10,10,10), fall, collide and
    settle.

## Judge checks

- **Gate.** `gate.py staging/<id>`: PASS, no warnings.
- **verify.sh.** Ran it myself and it succeeded. It ran the selftest, then:
  - re-walked all 7 files;
  - byte-compared every one of the 1,600 samples with its source `states`
    storage;
  - checked T against `num_samples` and `actions` rows, and the sum of T
    against `total`;
  - proved that every non-emitted demo is a byte duplicate;
  - checked orphan files and the manifest totals.
- **Pins.** `SHA256SUMS` of the 7 downloads matches the `files.tsv` pins.
  `build.sh` reads only `.data/downloads`. The Python scripts have no network
  imports, and there are no credentials.
- **Independent locate.** For 14 random samples (2 per file),
  `mmap.find` located each sample's bytes exactly once as a contiguous run
  in its source HDF5, and each sha256 matches the index.
- **Byte inspection** of 12 samples (3 per series), with stdlib
  `struct`/`array`:
  - Every free-joint quaternion has norm 1.000000000000 at every step.
  - Arm joints lie in rad ranges. Fingers are ±0.0208 at reset. Unused objects
    sit at (10,10,10) with identity orientation.
  - The time column is the 0.05 s ramp.
  - The six low byte lanes carry 7.4-7.97 bits of entropy, and the
    sign/exponent lane 2.0-2.6.
  - zlib-6 ratio is 0.77-0.85, xz 0.70-0.80.
  - Genuine double precision, not widened float32.
- **Cross-sample redundancy**, measured over all samples:
  - No state row repeats across samples in any series, with or without the
    reset row.
  - Share of values equal to the value at the same (step, column) in at least
    one other demo, excluding time:

    | series | share | where it comes from |
    |---|---|---|
    | lift | 4.5% | cube quaternion x/y zeros |
    | can | 20.5% | parked milk/bread/cereal columns; partial per column, and whole parked-block rows are distinct from step 1 |
    | square | 13.7% | the round-nut block, identical in all demos for steps 0-47; distinct rows after that, but resting columns keep shared values |
    | tool_hang | 3.2% | |

  - Temporal repeat (same column as the previous step), excluding time:

    | series | share |
    |---|---|
    | lift | 15.1% |
    | can | 0.8% |
    | square | 16.2% |
    | tool_hang | 11.3% |

  - Non-blocking documentation gap: the README says can's unused-object
    columns are "not identical across demos". That holds only for whole block
    rows. Per value, about 20% of can values coincide with another demo, which
    is more than the documented square-only 6.3%. Within each sample the
    content is native simulator state, so this does not block acceptance.
- **Rights.** Read the saved card, API record and LICENSE myself (quotes
  above). A web search turned up no conflicting data license.
- **Novelty.**
  - `novelty.py` with the HF URL and terms (robomimic, robosuite, mujoco,
    MjSimState, d4rl, minari, libero, robot, quaternion, joint angle,
    manipulator, gripper, franka, panda, qpos, qvel) matched only this staging
    recipe and its own ledger row.
  - `--type rigid_body_sim_state`, `--instrument` and `--archive` each
    returned 0.
  - The nearest semantic families are `tum_rgbd_groundtruth_pose_f64`,
    `naif_mro_sc_bus_attitude_ck_f64` and `figshare_rmd17_trajectories_f64`.
  - zlsim verdict OK, with nearest distances 0.066-0.111.
