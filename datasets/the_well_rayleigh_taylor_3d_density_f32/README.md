# The Well Rayleigh-Taylor instability (At = 0.25): 3-D density cubes (float32)

Native float32 128 x 128 x 128 **density** cubes of incompressible miscible
two-fluid Rayleigh-Taylor turbulence from The Well (Polymathic AI) dataset
`polymathic-ai/rayleigh_taylor_instability`, pinned at revision
`75166ae3304f95747519ce35c2e03c0c295a2691`.

- Equations (card): variable-density incompressible Navier-Stokes for two
  miscible fluids with common molecular diffusivity (continuity, momentum
  with gravity and viscous stress, ∇·u = -κ∇·(∇ρ/ρ)).
- Solver: TurMix3D DNS (CEA DAM / Cambridge: S. Nixon, R. Watteaux,
  S. B. Dalziel). Uniform Cartesian grid on [0, 1]^3, periodic in x and y,
  slip walls at z = 0 and z = 1. z is vertical: the heavy fluid (ρ = 1.0)
  starts on top of the light fluid (ρ = 0.6). With At = (ρh - ρl)/(ρh + ρl)
  = 0.25 the light level is exactly 0.6.
- Initial perturbation: log-normal horizontal energy spectrum with random
  phases. The card lists 13 initial-condition cases per Atwood number
  (varying μ, σ and the phase range). The At_25 files hold 9 train, 2 valid
  and 2 test trajectories.
- Saved steps: 119 (the card says "60 time-steps"; the file's
  `/dimensions/time` has 119 entries, t = 0 .. 59.0, about 0.5 apart).
- File used: `data/train/rayleigh_taylor_instability_At_25.hdf5`,
  35,953,573,888 bytes. Pins (size, LFS sha256, xet hash) are in
  `sources.tsv`.

## License

CC BY 4.0. The pinned dataset card (`README.md`, SHA-256
`5785965183aa3815c69548068b826fccf3095dc3ebdedc2f004cdcc75eefe158`, 8,672
bytes) has `license: cc-by-4.0` in its YAML front matter. The HF API reports
`cardData.license = cc-by-4.0` and the tag `license:cc-by-4.0`, and the
repository is not gated. `download.sh` re-checks all of these live. This is
the same licensing as the accepted `the_well_acoustic_scattering_maze_pressure_f32`,
`the_well_gray_scott_reaction_diffusion_b_f32` and
`the_well_post_neutron_star_merger_density_f32`. Cite The Well
(arXiv:2412.00568) and Cabot & Cook 2006 (Nature Physics 2, 562), as the
card asks.

## What is fetched

The 36 GB file is never downloaded whole. The recipe fetches:

1. bytes 0-65535 (superblock, object headers, group B-trees, heaps; the
   metadata ends at byte 15,738) and bytes 8392704-8395103
   (`/boundary_conditions/*/mask`, `/dimensions/time`, `/dimensions/x|y|z`,
   `/scalars/At`);
2. 45 cubes of 8,388,608 bytes at
   `density_address + (traj * 119 + t) * 8388608`.

The parsed header gives `/t0_fields/density` shape (9, 119, 128, 128, 128),
IEEE F32LE, layout class 1 (contiguous), no filter pipeline, address
16,777,216 and size 8,984,199,168. `/t1_fields/velocity`
(9, 119, 128, 128, 128, 3) follows at 9,000,976,384. The address, shape,
layout class and filters are re-derived from the parsed object header in
download, build and verify, and the offsets are computed from them. The
pinned values are only asserted.

Fetched total: 377,487,360 bytes of cubes plus 67,936 bytes of HDF5
metadata, plus about 17 KB of API JSON and the card.

## Selection rule

- **Atwood number:** At = 0.25 only. Other Atwood files put the
  light-fluid plateau at a different level (0.882, 0.778, 0.333, 0.143). That
  is a different two-level lattice, so it is a different family and is not
  mixed in.
- **Field:** density only. Velocity is a different quantity and would be a
  separate family.
- **Split:** train only, all 9 trajectories.
- **Steps:** t = 86, 94, 102, 110, 118 (sim time 43.0, 47.0, 51.0, 55.0,
  59.0). That gives 45 cubes.
  - Early steps are nearly two-valued: thin interfaces between the 0.6 and
    1.0 plateaus. Mixing develops at very different rates per trajectory.
    Mid-plane probes (one 128 x 128 x-slice per (traj, t)) measured the
    mixing fraction, i.e. the share of voxels farther than 1e-5 from both 0.6
    and 1.0:

    | traj | t=40 | t=60 | t=70 | t=80 | t=90 | t=100 | t=118 |
    |-----:|-----:|-----:|-----:|-----:|-----:|------:|------:|
    | 0 | 0.31 | 0.50 | 0.59 | 0.68 | 0.78 | 0.88 | 0.99 |
    | 2 | 0.27 | 0.61 | 0.76 | 0.87 | 0.97 | 1.00 | 1.00 |
    | 3 | 0.11 | 0.15 | 0.24 | 0.40 | 0.70 | 0.87 | 1.00 |
    | 4 | 0.11 | 0.18 | 0.36 | 0.63 | 0.94 | 1.00 | 1.00 |
    | 6 | 0.18 | 0.39 | 0.53 | 0.65 | 0.77 | 0.84 | 0.97 |

    Trajectory 3, the slowest in the mid-plane probes, measured 0.58 / 0.64
    / 0.70 at t = 84 / 86 / 88 (four x-slices). The full cube at t = 86
    measured 0.651.
  - So the window starts at 86. The full cube at traj 3, t = 86 has 993,549
    distinct values, min 0.5999945, max 1.0000021 and mean 0.79999.
  - In the realized build, full-cube statistics show trajectory 6, not
    trajectory 3, is the least mixed. Mid-plane slices under-sample it.
    Realized full-cube mixing fractions per trajectory at t = 86 / 118:
    traj 0 0.745 / 0.983, 1 0.770 / 0.986, 2 0.864 / 0.998,
    3 0.651 / 0.997, 4 0.770 / 0.999, 5 0.874 / 1.000, 6 0.603 / 0.933,
    7 0.685 / 0.958, 8 0.757 / 0.986. Over all 45 cubes the minimum is 0.603
    (traj 6, t = 86), the median 0.914 and the maximum 0.9998. All are well
    above the 0.45 floor.
- **Floor** (build and verify, fatal): every emitted cube must have mixing
  fraction ≥ 0.45, values in [0.59, 1.01], a modal bit pattern ≤ 35% of
  voxels and ≥ 10% distinct values. No frames are silently dropped. If a
  cube fails, the build stops.

## Pure-fluid plateaus are physics, not fill

Unmixed fluid sits at 0.6 or 1.0 with only last-ulp to ~100-ulp numerical
variation, for example 0.5999945 … 0.6000002 and 0.9999999 … 1.0000021.
This is real stored solver output, not a fill or no-data value. The
plateaus are spread over many bit patterns: in the traj 3, t = 86 cube the
most common single value covers only 51,468 of 2,097,152 voxels (2.5%),
although about 35% of voxels are within 1e-5 of a plateau. The worst
realized cube, traj 6 at t = 86, has its most common value (0.9999995) on
328,272 voxels (15.7%) and 1,040,494 distinct values. Across the 45 cubes
the median modal count is 39,535 (1.9%), and distinct values range from
993,549 to 1,727,982 per cube. The index
records `light_plateau_values`, `heavy_plateau_values`, `mixing_fraction`,
`mixing_fraction_coarse` (tolerance 1e-3), `mode_value(_count)` and
`distinct_values` per cube, so a reviewer can judge any one-value flag.

At late steps the mixing zone reaches the walls. Example: traj 2, t = 118
has no voxel within 1e-5 of 0.6 (min 0.60006), mixing fraction 0.998 and
1,727,982 distinct values. These cubes are kept. They show the same
quantity in the same simulation, later in its evolution.

## Homogeneity

Every sample has the same quantity (non-dimensional density), the same
Atwood number and therefore the same two plateau levels, one solver, one
128^3 grid, one boundary setup and one storage format. Trajectories differ
only in the initial perturbation spectrum and phases. The kept steps span
developed turbulence up to the end of the run. Mass conservation holds:
every probed cube has mean ≈ 0.800.

## Conversion

Bytes `[offset, offset + 8388608)` of the pinned file are exactly one C-order
(128, 128, 128) F32LE slab `/t0_fields/density[traj, t, :, :, :]`. Each is
written unchanged as one raw little-endian float32 sample with axes (x, y, z),
z fastest. Nothing is clipped, rescaled, transposed or resampled. Index
min/max come from the stored float32 values. Sample files are
`traj<k>_t<ttt>.bin`.

## Validation

- `download.sh`
  - Checks the live revision API: sha, ungated, CC BY 4.0, 15 HDF5 files.
  - Checks the tree API: size, LFS sha256 and xet hash of the At_25 train
    file.
  - Checks the card: SHA-256, license line and key description strings.
  - Requires HTTP 206 with an exact `Content-Range` and the pinned identity
    (`x-linked-etag`, `x-xet-hash` or `etag`) in the response chain, with
    byte-granular resume and stall-based curl limits (no `--max-time` on
    cubes).
  - Validates the HDF5 layout and checks every cube: exactly 8,388,608
    bytes, finite, within [0.59, 1.01], ≥ 1,000 distinct values.
- `build.sh`
  - Runs `scripts/selftest_rt_density.py`. It builds a hand-written
    synthetic Well-layout HDF5 file, checks that cube offsets decode the
    right cubes, and confirms that corrupt checksum, filter, dtype, chunked
    layout, address, shape, time order, z extent, Atwood number,
    n_trajectories and overlapping storage are each rejected. It also tests
    the plan, the cube checks, the mixing floor (a synthetic nearly
    two-valued cube is rejected) and the header checks.
  - Then re-parses the metadata, derives the plan, enforces the floors,
    rejects duplicates, and writes the samples, `samples.jsonl` and
    `ingest_stats.json`.
- `verify.sh`
  - Re-derives everything from the downloads and byte-compares each sample
    with its fetched range.
  - Recomputes all statistics and, through a second decode path (struct),
    extrema and plateau counts.
  - Rejects extra files, duplicates, constant cubes and mismatched manifest
    totals.

`scripts/well_h5.py` is the accepted Well reader, copied unchanged in logic
from `datasets/the_well_acoustic_scattering_maze_pressure_f32/`.

## Questionable points

- Archive breadth: this is the fourth The Well recipe. The bytes differ
  from the other three (a 2-D acoustic field with walls, 2-D Gray-Scott
  concentration, log-spherical GRMHD density). This one is a 3-D bounded
  two-level field with ulp-noise plateaus and a continuous mixing zone.
  zlsim decides whether it is distinct from `pdebench_2d_cfd_turb_m1_density_f32`
  and the other smooth simulation fields.
- The one-value flag may fire because of the plateaus; see the section
  above. The realized mode share is at most 15.7% (traj 6, t = 86, value
  0.9999995) with a median of 1.9%. The heavy-fluid plateau of the slow
  trajectories is the main contributor.
- Late cubes (t = 110, 118) are nearly fully mixed and no longer bimodal. The
  family therefore spans "bimodal with a mixing zone" to "fully mixed". Both
  are the same physical field at different stages of one process.
- The card's "60 time-steps" disagrees with the 119 stored steps. The
  recipe uses the stored `/dimensions/time` and asserts 119 entries ending
  at 59.0.
- Only 9 trajectories exist in the train file. Five steps each, 8 saved
  steps (~4 time units) apart, keeps them as separate natural records
  without taking near-duplicate consecutive frames.
