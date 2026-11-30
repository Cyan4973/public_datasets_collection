# The Well acoustic scattering (maze): pressure frames (float32)

Native float32 256 x 256 acoustic **pressure** fields from The Well
(Polymathic AI) dataset `polymathic-ai/acoustic_scattering_maze`, pinned at
revision `8df383a3223f40f7ce66fe77b4ff4d7006dbc272`.

- Equations (card): 2-D variable-coefficient linear acoustics,
  ∂p/∂t + K(∂u/∂x + ∂v/∂y) = 0, ∂u/∂t + (1/ρ)∂p/∂x = 0, ∂v/∂t + (1/ρ)∂p/∂y = 0.
- Medium: K = 4 everywhere. ρ is a random maze, upsampled by nearest
  neighbour to 256 x 256: walls ρ = 10^6, paths ρ = 3. The stored density is
  exactly 1000003.0 (walls) and 3.0 (paths) in the probed trajectories.
  About 57% of cells are walls.
- Initial condition: flat zero pressure with 1-6 high-pressure rings placed
  along maze paths (intensity U(3, 5), radius U(0.01, 0.04)).
- Boundaries: reflective walls in x, open in y.
- Solver: Clawpack/PyClaw finite volume, CFL-adaptive time step, double
  precision, stored as float32. 202 saved frames at t = 4 i / 201,
  i = 0..201 (the card says "201 steps": that is 201 intervals).
- Files: 20 HDF5 chunks of 15,980,298,240 bytes, 100 trajectories each
  (chunks 0-15 train, 16-17 valid, 18-19 test).

Full pins for the five chunks used (path, size, LFS sha256, xet hash) are
in `sources.tsv`.

## License

CC BY 4.0. The pinned dataset card (`README.md`, SHA-256
`b5e1bb11…79024eae`, 5,397 bytes) has `license: cc-by-4.0` in its YAML front
matter. The HF API reports `cardData.license = cc-by-4.0` and the tag
`license:cc-by-4.0`. The card says "This Dataset is part of The Well
Collection". `download.sh` re-checks all of these live. Cite The Well
(arXiv:2412.00568) and Clawpack (Mandli et al. 2016), as the card asks.

## What is fetched

Nothing close to a whole file is downloaded. Per used train chunk
(0, 3, 6, 9, 12), the recipe fetches:

1. bytes 0-65535 (superblock, object headers, group B-trees, heaps; the
   parsed metadata ends at byte 17,208), and bytes 8392704-8396583
   (`/boundary_conditions/*/mask`, `/dimensions/time`, `/dimensions/x`,
   `/dimensions/y`);
2. for trajectories 0, 4, ..., 96: the 262,144-byte density map
   `/t0_fields/density[traj]` at `density_address + traj * 262144`. It is
   used only for the per-frame wall and path statistics and is never
   emitted;
3. five 262,144-byte pressure frames per trajectory, at
   `pressure_address + (traj * 202 + t) * 262144`.

`pressure_address` (50,331,648) and `density_address` (16,777,216) are
re-derived from each chunk's own layout messages and asserted. The probe of
chunks 0 and 3 found byte-identical metadata.

Fetched totals: 625 pressure frames (163,840,000 bytes; 604 are emitted,
see Realized scope), 125 density maps
(32,768,000 bytes) and 347,080 bytes of metadata, so about 196,955,080
bytes. Each slab needs its own range request (about 760 requests).

## Selection rule

- **Variant:** maze only. The Well's `acoustic_scattering_inclusions` and
  `acoustic_scattering_discontinuous` are different media and are not
  mixed in.
- **Field:** pressure only.
- **Split:** train only, chunks 0, 3, 6, 9 and 12 (500 trajectories, each
  with its own maze and source rings).
- **Trajectories:** 0, 4, 8, ..., 96 per chunk (25 per chunk, 125 total).
- **Steps:** trajectory rank r = traj / 4 takes t = 70 + 26·m + 6·(r mod 4),
  m = 0..4. That is 70..192 over 20 distinct steps (sim time 1.39 to 3.82
  of [0, 4]).
  - Steps below 70 are never used. Step 0 holds only the rings (≥ 99%
    exact zeros). Probes of chunk 0 trajectory 0 found exact zeros at 90%
    (step 5), 63% (step 20), 45% (step 40) and 17% (step 80). In chunk 3,
    5 of 8 probed trajectories were still ≥ 30% zero at step 60.
  - The window stops at 192 rather than 201. Late frames are not much
    more diffuse (path RMS stays at 0.17-0.21 from step 80 to 201, and
    max |p| stays near 1), but the stagger fits that way.
- **Scope rule** (build and verify, data-driven, per frame): a frame is
  emitted only if at most 50% of its cells are exactly ±0.0. Some mazes have
  sealed pockets the wave never reaches. Probed chunk 3 trajectory 0 still
  had 26% exact zeros at step 201. Such frames stay in scope as long as the
  wave has filled most of the domain. Dropped frames are listed in
  `filtered/<id>/ingest_stats.json`.

## Realized scope

Build of 2026-11-30 (download 197,182,890 bytes in total, including API
metadata and logs):

- **604 samples**, 158,334,976 bytes (39,583,744 float32 values), one
  262,144-byte 256 x 256 frame each, from 125 trajectories in 5 chunks
  (chunk 0: 122, chunk 3: 119, chunk 6: 124, chunk 9: 120, chunk 12: 119)
  over 20 distinct saved steps (70..192).
- **21 of 625 planned frames dropped** by the 50% exact-zero rule, with
  zero fractions from 0.508 to 0.725. All are early steps (13 at step
  70/76, the rest 82..122) in slowly filling mazes. Chunk 9 trajectory 0
  loses 3 of its 5 frames. The full list is in `ingest_stats.json`.
- Global range: -2.620 to 1.903. Per-sample RMS 0.027 / 0.111 / 0.344
  (min / median / max).
- Exact-zero fraction per sample 0.0003 / 0.135 / 0.493. Exact zeros on
  path cells 0 / 0 / 0.437. Fraction with |p| < 1e-6 is 0.29 / 0.48 / 0.82
  (most of these cells are the evanescent wall interior). Wall fraction
  0.554 / 0.571 / 0.619.
- Distinct values per sample 29,388 / 56,054 / 65,503. Largest count of a
  single bit pattern is 27,455 of 65,536 (+0.0 and -0.0 are counted
  separately here), below the 50% cap. Subnormals per sample
  86 / 2,027 / 15,092.
- Aggregate SHA-256 of the samples:
  `34496e0992a682a2307f680a2666132aa18cc481f20f577f0e39ec162c192b35`.

## What the values look like (probes)

Measured on chunk 0 trajectory 0 (wall fraction 0.572) at steps 80 / 120 /
200:

- range: about [-1.1, 1.3] / [-0.92, 1.13] / [-0.90, 0.87]
- exact zeros: 17% / 4.3% / 0.9% (path cells: 13.6% / 1.5% / 0%)
- distinct float32 values: 53,398 / 62,040 / 64,682 of 65,536
- inside walls the pressure is evanescent: max |p| about 0.17 near the
  interfaces, falling to 1e-11..1e-44 deeper in, so 1.7k-3.5k values per
  frame are subnormal; 39-56% of cells have |p| < 1e-6
- path RMS: 0.21 / 0.18 / 0.17

The family therefore mixes sharp O(1) wavefronts and interference on the
paths with an exponentially decaying, tiny-magnitude wall interior. That is
the physics (ρ = 10^6 gives a sound speed of 0.002 inside walls), not fill.
The index records per frame `zero_fraction`, `near_zero_fraction`
(|p| < 1e-6), `subnormal_values`, `wall_fraction`, `wall_abs_max`,
`path_zero_fraction` and `path_rms`.

## Homogeneity

Every sample is one quantity from one setup: the pressure of one PDE with
the same K, the same two-level ρ, one 256 x 256 grid, one save lattice, one
solver and one storage format. Trajectories differ only in maze geometry and
source rings, which is content variation of one physical system.

## Conversion

Bytes `[offset, offset + 262144)` of the pinned file are exactly one C-order
(256, 256) F32LE slab `/t0_fields/pressure[trajectory, t, :, :]`. They are
written unchanged as one raw little-endian float32 sample with axes (x, y),
y fastest. Nothing is clipped, rescaled, flushed, transposed or resampled.
Index min/max come from the stored float32 values.

## Validation

- `download.sh`
  - Checks the live revision API: sha, ungated, CC BY 4.0, 20 HDF5 files.
  - Checks the tree API: sizes, LFS sha256 and xet hashes.
  - Checks the card: SHA-256, license line and key description strings.
  - Requires HTTP 206 with an exact `Content-Range` and the pinned identity
    (`x-linked-etag`, `x-xet-hash` or `etag`) in the response chain, with
    byte-granular resume and stall-based curl limits.
  - Validates each chunk's HDF5 layout: shapes, F32LE, contiguous, no
    filters, pinned addresses, no storage overlap, time lattice, x/y
    extents, n_trajectories.
  - Checks every frame (finite, |p| ≤ 32, not constant) and every density
    map (finite, positive, both walls and paths present).
- `build.sh`
  - Runs `scripts/selftest_asm_p.py`. It builds a hand-written synthetic
    Well HDF5 file and checks that slabs are decoded correctly. It confirms
    that corrupt checksum, filter, dtype, chunked layout, address, shape,
    time order, x extent, n_trajectories and overlapping storage are each
    rejected. It also tests the plan, the frame and density checks, the
    scope rule and the header checks.
  - Then derives the selection, applies the scope rule, enforces the
    emitted-sample floors, rejects duplicates, and writes the samples,
    `samples.jsonl` and `ingest_stats.json`.
- `verify.sh`
  - Re-derives everything from the downloads and byte-compares each sample
    with its fetched range.
  - Recomputes extrema, zero and distinct counts through a second decode
    path (struct).
  - Rejects extra files, duplicates, constant samples, decision drift and
    mismatched manifest totals.

## Questionable points

- Similarity risk: smooth float32 simulation fields have scored WEAK
  before. The nearest local families are the accepted The Well Gray-Scott
  B concentration (128 x 128, different PDE) and
  `pdebench_2d_cfd_turb_m1_density_f32`. The large tiny-magnitude wall
  interior and the exact-zero pockets may set this family apart, or may
  make it look like other sparse fields. zlsim decides.
- The x/y coordinate vectors are stored as [0, 1], while the card says
  [-1, 1]. Only the field values are emitted, so this does not matter.
- The 50% exact-zero rule is a judgment call. Without it, early frames of
  slowly filling mazes would be mostly zero.
