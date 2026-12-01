# Unitree G1 + Dex3 teleoperation joint-state float32 development

## Outcome

Accepted `hf_unitree_g1_dex3_teleop_joint_state_f32`, after one repair cycle.

It contains the measured joint angles of the Unitree G1 humanoid's two 7-DoF arms and its two 7-joint Dex3 three-finger hands, recorded during human teleoperation of 12 tabletop manipulation tasks. Each teleoperation episode is one sample.

This is the first robot joint-state family at 32 bits. Robot and human joint-angle trajectories already exist at 64 bits:
- `dataverse_mst_phri_robot_handle_force_torque_f64`
- `robomimic_v15_mujoco_sim_states_f64`
- `simtk_addbiomechanics_inverse_dynamics_joint_torque_f64`

The novelty is therefore new content in a known modality, from a new source and instrument (a humanoid with dexterous hands).

Repair 1 split the single series into two primary series by repository `robot_type`. The two groups share the robot, the joint list and the unit, but their arm encoder values sit on different numeric lattices.

## Source and rights

- Source: 12 of the 13 real-robot repositories named `unitreerobotics/G1_Dex3_<Task>_Dataset` on Hugging Face, each pinned to a commit in `repos.tsv`. The tasks are BlockStacking, CameraPackaging, ObjectPlacement, Pouring, ToastedBread, PickApple, PickBottle, PickCharger, PickDoll, PickGum, PickSnack and PickTissue.
- Downloaded: 13 data parquet files (510,302,375 B), each pinned by size, LFS sha256 and row count, plus `meta/info.json`, `meta/stats.json` and `README.md` (each sha256-pinned) and the API revision JSON. Camera videos are never fetched.
- Excluded:
  - `G1_Dex3_GraspSquare_Dataset`: its parquet is byte-identical to BlockStacking's (sha256 `d49fd8e3…1d7b`).
  - All other unitreerobotics families (Dex1 grippers, Isaac Lab `*_Sim`, WBT, Brainco, R1, Z1): different hardware, state dimension or generation process.
- License: Apache-2.0.
  - Every pinned card has YAML front matter `license: apache-2.0` and the body line `**License:** apache-2.0`.
  - The HF API reports `cardData.license = apache-2.0`, not gated and not private, at each pinned sha.
  - `download.sh` re-checks all of this for every repository.

## Shape and conversion

- **Natural record.** One natural record is one LeRobot episode: the contiguous run of parquet rows sharing one `episode_index`.
- **Sample format.** The sample is that episode's `observation.state` LIST<FLOAT> values written as a row-major little-endian float32 `[frames, 28]` matrix:
  - columns 0-13 are the arm joints (shoulder pitch/roll/yaw, elbow, wrist roll/pitch/yaw, left then right);
  - columns 14-27 are the Dex3 hand joints in info.json order.
- **Decoder.** `scripts/minipq.py` is a pure-stdlib parquet reader extended from the accepted constellaration reader. It handles:
  - FLOAT and INT64 physical types;
  - repetition and definition levels (max_rep 1, max_def 3);
  - a PLAIN dictionary page followed by RLE_DICTIONARY and PLAIN-fallback data pages.
- **Values.** Dictionary-coded values are mapped back to their PLAIN dictionary bytes. Nothing is rescaled, re-quantised or reordered.
- **Structural checks (all fatal).** Identical 7-leaf schema, exactly 28 non-null finite floats per row, contiguous episodes, `frame_index` 0..n-1 per episode, contiguous global `index`, and per-repository episode and frame totals equal to info.json.
- **Series routing.** Routing uses the pinned `robot_type` from `repos.tsv`, which is asserted equal to info.json. Build and verify share a per-episode lattice assertion on the share of arm values that are integer multiples of 2^-22: a Unitree_G1 episode fails below 0.60 and a Unitree_G1_Dex3 episode fails above 0.35.
- **Glitches.** 307 isolated encoder glitches (|angle| > 2π) are kept verbatim and counted. They also appear in the upstream stats.json min/max.

## Accepted output

| series | repos | samples | frames (min / median / max) | values | bytes | arm 2^-22 share per episode |
|---|---|---|---|---|---|---|
| `g1_dex3_observation_state_unitree_g1_f32` | 5 (Unitree_G1) | 1,441 | 1,109,324 (49 / 721 / 6,791) | 31,061,072 | 124,244,288 | 0.71252 – 0.852905 |
| `g1_dex3_observation_state_unitree_g1_dex3_f32` | 7 (Unitree_G1_Dex3) | 1,410 | 1,196,995 (297 / 724 / 4,434) | 33,515,860 | 134,063,440 | 0.062345 – 0.21996 |

- Episodes decoded: 2,851. Episodes kept: 2,851 (0 dropped).
- Primary values: 64,576,932.
- Primary bytes: 258,307,728.
- Median sample: 20,188 values for unitree_g1 and 20,272 for unitree_g1_dex3.
- Zero-delta fraction of consecutive frames: 0.0671 for arms, 0.0714 for hands.
- Glitches: 307 values in 260 frames.

## Judge checks

- **gate.py**: PASS with no warnings (2,851 samples, 64,576,932 values, 258,307,728 B, width 32).
- **verify.sh**: I re-ran it myself and it exited 0. The self-test is ok; 2,851 samples were verified byte-for-byte; the per-series manifest counts match; the upstream stats.json cross-check is ok. build.sh and verify.sh make no network calls.
- **Independent stats check on the stored sample files**: I wrote my own stdlib script that reads the stored `.bin` files directly. In all 12 repositories:
  - per-joint min/max equal upstream LeRobot `stats.json` exactly;
  - frame counts equal stats.json `count`;
  - max |Δmean| is 7e-7 and max relative Δstd is 2.6e-5 (verify does not check std).
- **Lattice, checked at the bit level** (lowest set significand bit ≥ 2^-22):
  - per repository: G1 arm shares 0.743–0.769, Dex3 arm shares 0.101–0.137;
  - by magnitude band: for |x| < 0.25, 0.759 against 0.040; for 0.25–0.5, 0.711 against 0.129.
  - The split is therefore a real regime difference and not a magnitude effect. Smallest arm steps are about 1–2 × 2π/2^19 in both groups, with the G1 values snapped to 2^-22.
- **Decode integrity**: zero arm frame-to-frame jumps above 0.3 rad in about 41M frame pairs, the same in the first four episodes of each repository (dictionary-coded region) as later (PLAIN region). No episode crosses the ToastedBread file boundary.
- **Fill and diversity**:
  - largest single-value share in any sample: 3.4% (median 0.56%);
  - distinct/total values per sample: 0.35–0.89;
  - no shared first-frame or frames-plus-means fingerprints between episodes, so no near-duplicates.
  - Exponents range from 2^-21 to 2^1, so 32 bits is the honest width.
- **Rights**: I read all 12 cards and API revision JSONs at the pinned commits. All say apache-2.0, not gated and not private, and none contains restriction language.
- **Novelty**: `novelty.py` finds no unitree, lerobot, humanoid or dex3 match locally, in the registry, the ledger or downstream. The only `robot_controller_telemetry` family is a 64-bit UR5 recipe. Measured zlsim breadth is OK: nearest distances are 0.0734 (downstream `wwpdb_atom_coords_f32`) and 0.0852 (local EMPAD).
- **Repair 1**: every point of the prior instructions is implemented in the code and text (routing, lattice assertion, two manifest series, per-series checks in verify, text fixes).
