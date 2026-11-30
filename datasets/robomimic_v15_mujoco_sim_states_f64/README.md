# robomimic_v15_mujoco_sim_states_f64

MuJoCo rigid-body simulator states from the robomimic v1.5 human-teleoperated
robot manipulation demonstrations (robosuite v1.5, Franka Panda, OSC_POSE
controller, 20 Hz control). Each sample is one demonstration's
`data/demo_<i>/states` matrix: T control steps x D state dims, the flattened
`MjSimState` `[time, qpos, qvel]`, stored by the producer as IEEE float64. It is
emitted unchanged, row-major as stored, as little-endian float64.

- Source: Hugging Face dataset repo `robomimic/robomimic_datasets`, pinned at
  commit `74fa018461f479cd9fd15b924a16103012096203`, files
  `v1.5/{lift,can,square}/{ph,mh}/demo_v15.hdf5` and
  `v1.5/tool_hang/ph/demo_v15.hdf5`. `files.tsv` pins size and sha256 (the HF
  LFS oid) for each file.
- Download: 528,264,649 bytes of HDF5 (7 files) plus about 3 KB of license
  evidence.

## License

The grant comes from two statements, both fetched and checked by `download.sh`:

1. **HF dataset card** (`README.md` at the pinned commit, sha256-pinned):
   - The front matter is `---\nlicense: mit\n---`, followed by "This
     repository contains some of the datasets released with the robomimic
     framework."
   - The HF API record for that commit carries `cardData.license = "mit"`, the
     tag `license:mit`, `gated = false` and `private = false`.
   - The repo is published by the official `robomimic` organization.
   - This card covers the data files in the repo, which are exactly the
     objects downloaded.
2. **robomimic GitHub LICENSE** (`ARISE-Initiative/robomimic`, commit
   `d309eaec`, sha256-pinned): "MIT License, Copyright (c) 2021 Stanford
   Vision and Learning Lab", with the standard MIT permission text.
   - This is a code license, quoted as corroboration only. The data grant is
     item 1.

To attribute, keep the MIT notice and cite Mandlekar et al., *What Matters in
Learning from Offline Human Demonstrations for Robot Manipulation*, CoRL 2021
(arXiv:2108.03298).

## Series (one per task, because the state layout differs)

| series | task (env_name) | D | upstream subsets | demos upstream | samples |
|---|---|---|---|---|---|
| `lift_states_f64` | Lift | 32 | ph 200 + mh 300 | 500 | 500 |
| `can_states_f64` | PickPlaceCan | 71 | ph 200 + mh 300 | 500 | 450 |
| `square_states_f64` | NutAssemblySquare | 45 | ph 200 + mh 300 | 500 | 450 |
| `tool_hang_states_f64` | ToolHang | 58 | ph 200 | 200 | 200 |

The PH and MH demos of one task share one series. They come from the same
simulator, robot, controller, model and state flattening; `build` asserts the
same D, env_name, env_version 1.5.0, robots [Panda] and control_freq 20 for
both.

**Duplicates:**

- Author-phase probes found 50 MH demos that match a PH demo on a full state
  row, for both can and square. For example, can/mh `demo_10` matches
  can/ph `demo_86`. These are probably MH's "better operator" subset, which
  re-uses PH demonstrations.
- lift has no such matches.
- `build` drops any MH demo whose states bytes are sha256-identical to an
  already-emitted demo of the same series. Each drop is listed in
  `filtered/<id>/build_summary.json`.
- `verify` checks that every non-emitted demo really is a byte duplicate.

Realized in the build phase: all 50 row matches are full sha256 duplicates.
can/mh keeps 250 of 300 demos, square/mh keeps 250 of 300, and lift/mh keeps
all 300.

**Excluded:**

- MG: machine-generated policy rollouts, a different generation process.
- `paired`: a can-only diagnostic subset of paired good/bad demos.
- `transport`: two-arm, about 100-D, a different robot configuration.
- All `low_dim_v15.hdf5` files: derived observations.
- Within each demo, `actions`, `interventions`, `policy_acting`,
  `user_acting`, `controller_info`, `user_info` and the `model_file` XML
  attribute. None of these are emitted, so no auxiliary series exists.

## State layout and value structure

Column 0 is simulation time:

- It is an exact 0.0 at the first step, then 0.05, 0.10, ... with float64
  accumulation error (for example 0.05000000000000003). This is a ramp with
  dt ≈ 0.05 s.
- `build` and `verify` require it to start at 0.0 and increase strictly. The
  realized dt range per series is recorded in `build_summary.json`.

The next columns are qpos:

- 7 Panda joint angles in rad.
- 2 gripper finger positions in m (0.020833 / -0.020833 at reset).
- 7 values per free-joint object: position in m, then a wxyz quaternion.

The remaining columns are qvel: 9 robot joint velocities, then 6 per object.

| task | objects (free joints) | D = 1 + qpos + qvel |
|---|---|---|
| Lift | cube | 1 + (9+7) + (9+6) = 32 |
| PickPlaceCan | milk, bread, cereal, can | 1 + (9+28) + (9+24) = 71 |
| NutAssemblySquare | square nut, round nut | 1 + (9+14) + (9+12) = 45 |
| ToolHang | stand, frame, tool | 1 + (9+21) + (9+18) = 58 |

Low-entropy structure that belongs to the native record is kept, and no
columns are stripped:

- The time ramp.
- Exact-zero qvel at the first step (every velocity is 0.0 at reset), plus
  occasional exact zeros for resting objects. Probed exact-zero fractions:
  lift/ph 5.0% and square/mh 2.2%.
- In single-object Can and Square, the unused objects (Can: milk, bread,
  cereal; Square: round nut) start at (10, 10, 10) with identity orientation,
  outside the workspace.
  - In the probed demo_0 files they fall freely onto the ground plane (z
    reaches about 0.01-0.02 m; qvel z is about -13 m/s just before impact),
    tumble, and come to rest.
  - Their columns are therefore dynamic early in an episode and
    near-constant afterwards.
  - A full-file probe of square/mh found no column that is zero in every
    demo.

`build_summary.json` reports, per series: the exact-zero fraction, the
float32-exact fraction, the columns that are zero in every sample, the median,
minimum and maximum values per sample, and the dt range. `verify` rejects any
series whose exact-zero fraction exceeds 0.75.

Precision: only the exact zeros and a few constants are float32-exact. Probed
demos:

- lift/ph demo_0: 18 of 1,888 values are float32-exact, all of them zeros.
- square/ph demo_0: 313 of 5,715, of which 262 are zeros.
- tool_hang/ph demo_0: 35 of 39,498.

So this is genuine double precision, not widened float32.

## Scope and sizes

Realized build output (build_summary.json; the author-phase predictions
matched exactly):

| series | samples | values | bytes | median values/sample (min..max) | exact zeros | float32-exact |
|---|---|---|---|---|---|---|
| lift | 500 | 1,305,376 | 10,443,008 | 2,016 (1,152..10,016) | 4.50% | 4.50% |
| can | 450 | 5,674,391 | 45,395,128 | 9,975.5 (5,822..74,550) | 0.36% | 0.45% |
| square | 450 | 4,643,460 | 37,147,680 | 8,527.5 (4,815..47,295) | 2.54% | 3.03% |
| tool_hang | 200 | 5,565,796 | 44,526,368 | 27,202 (19,256..43,152) | 0.12% | 0.13% |

Total: 1,600 samples, 17,189,023 values, 137,512,184 bytes. The median
column is the mean of the two middle values; `verify` logs the upper median
(can 10,011, square 8,550). Realized dt range: 0.04999999999997229 to
0.05000000000006111 s. No column is zero in every sample of any series.

Where the zeros are (build-phase scan of the realized samples):

- can (exactly 45 per sample) and tool_hang (exactly 34 per sample): all of
  them are in the first (reset) row. That row has time 0, all velocities 0,
  and the zero components of the initial quaternions.
- square (exactly 262 per sample): 27 are in the reset row. The other 235
  are the unused round nut, whose quaternion x/z and angular-velocity columns
  (21, 23, 40, 42, 44) are exactly 0 for the first 48 steps of every demo.
- lift: the count varies per sample, mostly resting-cube velocities.

Cross-sample repetition, a known caveat: in square, the unused round nut's
13 columns (qpos 17-23, qvel 39-44) are bit-identical across all 450 demos
for the first 48 steps. The nut starts at (10, 10, 10) and its free fall is
deterministic. After step 48 the trajectories diverge. This repeated block is
6.3% of the square series' values. It belongs to the native record and is
kept. In can, the unused objects' columns are not identical across demos.

Lift episodes are short. The median PH demo is 48 steps (1,536 values) and
the shortest demo is 36 steps (1,152 values). The merged lift series median is
2,016 values, above the 1,000-value floor but not by much. Every sample is one
whole demonstration; nothing is concatenated or sharded.

## Author-phase probe evidence

These probes used HTTP range reads only, through the same walker. Nothing
was fully downloaded.

- **Every demo's states header, all 7 files:** f64, CONTIGUOUS, no filter
  message, with D = 32/71/45/58 as expected.
- **lift/ph, full validation:**
  - Covers all 200 demos: time ramp, T == num_samples == actions rows.
  - Sum of T = 9,666 = `/data` total.
  - dt from 0.04999999999999449 to 0.05000000000000004.
  - 5.04% exact zeros; float32-exact values are almost all zeros.
- **square/mh, full validation:**
  - Covers all 300 demos.
  - Sum of T = 80,731 = total.
  - dt from 0.04999999999997229 to 0.05000000000006111.
  - 2.16% exact zeros, 2.58% float32-exact.
- **PH vs MH duplicates:** compared via a hash of state row 5 of every demo.
  - can: 50 MH demos match PH demos.
  - square: 50 MH demos match PH demos.
  - lift: 0 matches.

## Conversion

The decoder is `scripts/robomimic_h5.py`, a pure-stdlib HDF5 walker. It
handles the h5py "earliest" layout:

- superblock v0;
- version-1 object headers with continuation blocks;
- symbol-table groups: a v1 B-tree of type 0, a local heap and SNOD nodes;
- v1 attribute messages, including variable-length strings resolved through
  `GCOL` global heaps.

Anything else raises an error: superblock v2/v3, v2 object headers, link
messages, and shared messages.

For each file, `scripts/robomimic_states.py`:

1. Requires the `/data` `env_args` JSON to give the expected `env_name`,
   `env_version = "1.5.0"`, `robots = ["Panda"]` and `control_freq = 20`, and
   requires the expected demo count.
2. Requires every `data/demo_<i>/states` to be:
   - IEEE f64 LE with shape (T, D_task);
   - CONTIGUOUS layout with no filter pipeline message (a chunked or filtered
     states dataset is fatal);
   - T == `num_samples` attribute == `actions` rows.
3. Requires the sum of T to equal `/data` `total`.
4. Copies the T*D*8 stored bytes to
   `samples/<id>/<series>/<ph|mh>_demo_<NNNN>.bin`.

Missing-value policy: the source has no missing values. The following are
fatal in download validation, build and verify:

- NaN, infinity, or |x| >= 1e6;
- a constant sample;
- a time column that does not form the ramp described above.

Nothing is imputed, clipped or reordered.

## Files

- `files.tsv`: the 7 pinned files.
- `download.sh`: license evidence, then resumable curl from
  `resolve/<commit>/...`, with size, sha256 and semantic validation before
  each rename.
- `build.sh` / `verify.sh`: decode, then re-derive independently.
  - Verify decodes with `array('d')` and byte-compares with the source
    storage.
  - It re-checks T against `num_samples` and `actions`, and the sum of T
    against `total`.
  - It also checks duplicates, orphan files, the zero-fraction ceiling and
    manifest totals.
- `scripts/selftest.py`: a synthetic writer for the same HDF5 layout, run
  before download, build and verify. It covers:
  - a byte-exact round trip, and duplicate dropping;
  - 11 build rejections: chunked states, filtered states, float32,
    big-endian, wrong D, NaN, non-ramp time, num_samples mismatch, actions
    mismatch, wrong env, total mismatch;
  - 3 verify tampers.

## Novelty

`novelty.py --terms robomimic mujoco robosuite d4rl minari` finds no match in
local recipes, the registry or the downstream corpus. Only this candidate's
own ledger entry matches. The vocabulary has no robot or physics-simulator
state type.

The nearest existing 64-bit material:

- n-body integration states (JANUS, i64);
- molecular-dynamics frames (rMD17);
- smooth f64 trajectories such as camera/vehicle poses and spacecraft
  attitude.

None of these is articulated rigid-body plus contact simulation, driven by a
human. Byte-level similarity is for the zlsim gate to measure.

Caveats:

- The data is simulated, not measured. It is still native simulator output,
  not a local numericization.
- The time column is a low-entropy ramp, and the first row of every sample
  has all-zero velocities.
