# ETH RSL GrandTour — ANYmal D ANYdrive measured joint position (float32)

The measured joint angle (rad) of each of the 12 ANYdrive series-elastic
actuators (LF/RF/LH/RH x HAA/HFE/KFE) of the ANYmal D quadruped, over every
GrandTour field mission that ships the `anymal_state_actuator` topic. Values
are published at the actuator-state rate (~400 Hz). There is one sample per
mission x actuator: the complete zarr array
`anymal_state_actuator/NN_state_joint_position`.

- Source: https://huggingface.co/datasets/leggedrobotics/grand_tour_dataset,
  pinned to revision `af6b6dd6f91696f8ec8c98134e195514834911b2`.
- License: data is under **CC BY-SA 4.0** (attribution to RSL, ETH Zurich;
  share-alike). The project website https://grand-tour.leggedrobotics.com/
  says: "All data is licensed under the Creative Commons
  Attribution-ShareAlike 4.0 International (CC BY-SA 4.0)" and "All software
  is licensed under the MIT License". The HF card metadata says `mit`, but
  this recipe follows the website's data license.
- Scope: 51 missions exist at the pinned revision. 48 carry
  `data/anymal_state_actuator.tar` and are pinned in `missions.tsv` (tar size
  and Git-LFS sha256). That gives 576 candidate samples (48 x 12) before the
  exclusion rules. The realized count is in
  `filtered/<id>/build_stats.json` and in the manifest.

## Values

Every value equals `float32(k * float32(2*pi/2^18))` for an integer tick `k`.
That is the joint-side 18-bit absolute-encoder lattice, computed by the drive
in float32. The probe of 2 missions (24 samples) gave:

- 100% of values on that exact lattice;
- tick spans of roughly 30k to 113k ticks per joint (the KFE knee joints use
  the widest range);
- 17k-49k distinct values per sample, 16-19% repeat-previous values, and a top
  value at 3-13% (from standstill phases).

The zarr export stores these values as `<f8`. Narrowing back to float32 is
exact for 100% of values, and the build asserts this per sample. So the
payload is the drive's native float32, not a remap. Values are not converted
to integer ticks.

## Pipeline

`download.sh` never downloads whole tars (16.4 GB total). It works in steps:

1. Re-check the pinned revision: tar sizes and LFS sha256 through the HF
   `paths-info` API, and the HF README identity.
2. Walk each tar's headers with 64 KiB range GETs: about 270 requests per tar,
   4 tars in parallel, about 3.5 min per tar, resumable per mission. Each
   member is about 1.1-1.9 MB, so every header costs a new request. Tar
   members per actuator are the `.zarray` plus the single chunk `0` of 25
   fields. The walk handles pax `x`/`g`, GNU `L` and ustar headers, verifies
   header checksums, and requires the end-of-archive block.
   Output: `walk/<mission>.members.tsv` and `walk/<mission>.targets.json`.
3. Range-fetch the 12 `NN_state_joint_position/0` members per tar, about
   1.4-1.9 MB each (about 0.9 GB total), resumable per member. Every request
   goes through the HF resolve URL with `-L`, because the signed CDN redirect
   expires and must not be stored.
4. Validate every member: tar name and size, the `.zarray` contract, and a
   blosc decode that checks the zero padding. Then write a sha256 ledger.

`build.sh` runs the synthetic decoder self-test. Then, for each member, it:

- parses the tar range;
- asserts the `.zarray` contract: `<f8`, 1-D `[N]`, one chunk of 33,554,432,
  blosc lz4 with shuffle=1, fill 0.0;
- decodes only the blosc blocks that cover `N*8` bytes. It validates the
  padding: the first full padding block is decoded and must be all zeros, the
  other padding blocks must be byte-identical to it, and the out-of-order
  multithreaded blocks must tile the frame exactly;
- narrows the values to float32 (exactness asserted) and writes
  `<mission>_<NN>_<joint>.bin`.

A sample is excluded (and logged) in any of these cases:

- fewer than 1,000 values;
- any non-finite value;
- any value that is not float32-exact;
- under 99.9% of values on the lattice;
- one value at 80% or more of the sample (fill-like standstill);
- fewer than 100 distinct values.

`verify.sh` re-derives every sample from the downloaded ranges and re-applies
the same rules. It checks that the index lists exactly the passing members
and that the bytes, sha256 and min/max match. It rejects constant samples
and byte-duplicate samples, and checks the index schema, the manifest
`sample_count` and `total_size_bytes`, the floors and the 1 GB cap.

Decoding uses only the standard library: `scripts/gt_zarr.py` has the LZ4
block decoder, the c-blosc v1 decoder and the tar walker.
`scripts/selftest_decoder.py` checks them against synthetic frames, including
these variants: split, non-split (0x10), stored streams, memcpy (0x02),
leftover block, out-of-order blocks, corrupted padding, and pax and GNU long
names.

## What is excluded

Only `state_joint_position` is emitted. These actuator fields are excluded:

- `gear_position`: the motor-side sibling lattice;
- `joint_velocity`: native f64, not f32-exact;
- `joint_acceleration` and `joint_torque`;
- `current`: full-entropy noise;
- `statusword`: 2 values;
- the IMU fields;
- the `command_*` targets and the PID gains (constant).

The 12 joints form one series: same quantity, unit, lattice and tick. They
differ only in range and gait role.

## Realized scope

Full build (48 missions): 576 samples, none excluded, 98,373,768 float32
values, 393,495,072 bytes. Samples hold 74,688 to 384,519 values (median
163,634). The most frequent value covers at most 20.2% of a sample, and
repeat-previous values reach at most 43.6% (standstill phases). The downloaded
member ranges total 892,200,512 bytes.

## Novelty notes

The only earlier GrandTour attempt was
`hf_grandtour_anymal_foot_contact_wrench_force_f64`. It used 64-bit
state-estimator forces and was rejected as a Strict v2 clone.
`zlsim.py gate` on the full build gave STRONG with no redundant series, sibling
clones, fill or interleave warnings:

- nearest family `usgs_shakemap_ground_motion_f32:shakemap_psa_f32`, fdist 0.50;
- production gap -17.4% (own ratio 4.98 vs production geomean 4.12);
- `hf_unitree_g1_dex3_teleop_joint_state_f32` is not among the 10 nearest
  (fdist > 0.61; 1.18 on the 24-sample probe).

The rotary-encoder family `ibl_bwm_wheel_encoder_position_rad_f64` is
64-bit, so it is not a 32-bit comparator.
