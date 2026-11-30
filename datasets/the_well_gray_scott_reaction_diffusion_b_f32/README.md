# The Well Gray-Scott reaction-diffusion: B-concentration snapshots (float32)

Native float32 128 x 128 fields of the autocatalyst concentration **B** from
the Gray-Scott reaction-diffusion simulations published in The Well
(Polymathic AI), dataset `polymathic-ai/gray_scott_reaction_diffusion`, pinned
at revision `913ef5679d5c4b4ccd6fcd52c055509dfbf190f9`.

- Equations: dA/dt = dA ΔA − AB² + F(1 − A); dB/dt = dB ΔB + AB² − (F + k)B
  (the standard Gray-Scott model that the card names; the card typesets
  "− AB²" in the B equation too, which looks like a typo, unverified against
  the generator code), with dA = 2e-5 and dB = 1e-5.
- Solver: MATLAB R2023a with Chebfun's stiff PDE integrator. Space is Fourier
  spectral (nonlinear terms pseudospectral), time is ETDRK4 with a 1 s step,
  and the state is saved every 10 s up to t = 10,000 s (1001 frames).
- Domain: [-1, 1]² periodic, 128 x 128 uniform grid.
- Six regimes, one HDF5 file each per split:

| regime | F | k | train file LFS sha256 (prefix) |
|---|---|---|---|
| bubbles | 0.098 | 0.057 | fc53a8d6 |
| gliders | 0.014 | 0.054 | b12aa07a |
| maze | 0.029 | 0.057 | 78344f11 |
| spirals | 0.018 | 0.051 | 25db53d4 |
| spots | 0.030 | 0.062 | 7a51b178 |
| worms | 0.058 | 0.065 | 4aa508c1 |

Full pins are in `sources.tsv`: path, size, LFS sha256 and xet hash.

## License

CC BY 4.0. The pinned dataset card (`README.md`, SHA-256
`80c8bd2a…7f680c96`, 9,070 bytes) has `license: cc-by-4.0` in its YAML front
matter. The HF API reports `cardData.license = cc-by-4.0` and the tag
`license:cc-by-4.0`, and the card says "This Dataset is part of The Well
Collection". `download.sh` re-checks all of these live. Cite The Well
(arXiv:2412.00568) and the generator (Daniel Fortunato,
github.com/danfortunato/spectral-gray-scott).

## What is fetched

Each train file is 21,021,851,648 bytes, with 160 trajectories x 1001 steps
x 2 fields. Nothing close to a whole file is downloaded. Per file, the recipe
fetches:

1. bytes 0-65535 (superblock, object headers, group B-trees, heaps), and
   bytes 8392704-8397995 (`/boundary_conditions/*/mask`, `/dimensions/time`,
   `/dimensions/x`, `/dimensions/y`, `/scalars/F`, `/scalars/k`);
2. the selected snapshots, 65,536 bytes each, at
   `B_address + (trajectory * 1001 + t) * 65536`. `B_address` is re-derived
   from each file's own `/t0_fields/B` layout message and must equal
   10,519,314,432 (A is at 16,777,216).

That is 1,800 snapshots, 117,964,800 bytes, plus about 0.45 MB of metadata.
Each snapshot needs its own request: snapshots of one trajectory are 120
steps (7.9 MB) apart, so there is nothing to merge. The realized download took 36 minutes.

## Selection rule

- **Split:** train only (160 trajectories per regime; valid and test hold
  20 each and are not used).
- **Trajectories:** 0, 4, 8, ..., 156 (40 per regime). The card's
  Training-set list of trajectories that "reach a stationary state" is parsed
  from the pinned card, and listed trajectories are skipped before download.
  Gliders loses 15 of its 40 (in gliders, B decays to exactly 0; a probe of
  trajectory 120 found max 1e-26 at t = 100 and all zeros from t = 500). The
  four spirals entries are not multiples of 4. Both IC families of the card
  (random Fourier series and Gaussian clusters) are covered.
- **Time indices:** trajectory rank r = traj / 4 takes
  t = 50 + 120·m + 30·(r mod 4), m = 0..7, so t runs from 50 to 980 over
  32 distinct indices. t < 50 (the random-noise initial transient) is never
  used. The stagger spreads time coverage without fetching more per
  trajectory.
- **Liveness scope rule** (build and verify, data-driven): a trajectory is
  emitted only if all 8 of its snapshots have max ≥ 0.05 and ≥ 50% distinct
  values. Otherwise the whole trajectory is dropped, so a decaying transient
  never enters the family. This is the backstop for gliders trajectories
  80, 84, 104, 124 and 128, which the card does not list but which come from
  the same mostly-dying IC family.
- **Near-duplicate rule:** walking a kept trajectory forward, a snapshot is
  dropped if its mean absolute difference from the last kept snapshot is
  below 1e-3 of that snapshot's value range. Probe: in bubbles trajectory 0,
  t = 900 vs 1000 differs by only 1.6e-4 of the range (a frozen pattern). In
  spots and maze the same pair differs by about 2e-2, and in spirals by about
  2e-1.

## Realized scope (build of 2026-11-30)

1,800 snapshots were downloaded (118,891,293 bytes including metadata, 36
minutes). The build emitted **1,760 samples, 115,343,360 bytes**
(28,835,840 float32 values).

| regime | trajectories kept | card-skipped | dropped not alive | near-duplicates dropped | samples |
|---|---|---|---|---|---|
| bubbles | 40 | 0 | 0 | 40 | 280 |
| gliders | 25 | 15 | 0 | 0 | 200 |
| maze | 40 | 0 | 0 | 0 | 320 |
| spirals | 40 | 0 | 0 | 0 | 320 |
| spots | 40 | 0 | 0 | 0 | 320 |
| worms | 40 | 0 | 0 | 0 | 320 |

The liveness rule dropped nothing: gliders trajectories 80, 84, 104, 124 and
128 all stay alive at the sampled steps. All 40 near-duplicate drops come
from bubbles, where many trajectories freeze early (trajectory 12 keeps only
t = 140 and 260). Some kept bubbles snapshots are only slightly above the
1e-3 threshold, so bubbles is still the most static regime. Per-trajectory
decisions are in `filtered/<id>/ingest_stats.json`.

## Homogeneity

Every sample is the same quantity: the dimensionless B concentration from
one equation, one solver, one 128 x 128 periodic grid, one diffusion pair and
one 10 s save lattice, stored the same way. The regimes differ only in the
reaction parameters (F, k) of that equation. Realized values lie in
[-0.00185, 0.652] (per-regime maxima 0.418 to 0.652, minima -0.0019 to
-0.0005).

Pattern morphology differs by regime: spots, stripes and labyrinths, moving
gliders and spirals, near-uniform backgrounds with bubbles. This is the
content variation of one physical system, not a change of unit or scale. If a
single regime is preferred, the samples are tagged by `regime`, so a
one-regime subset (for example spirals, 320 samples) is a filter away.

## Background share (mode-dominance check)

B has no single dominant value. Realized samples have 16,367 to 16,384
distinct values per 16,384-cell field (median 16,381). The zlsim mode share
is 0.0001. Some regimes have a large near-zero background. The share of cells
with |B| < 1e-3, per regime (min / median / max):

| regime | min | median | max |
|---|---|---|---|
| bubbles | 0.044 | 0.268 | 0.883 |
| gliders | 0.228 | 0.319 | 0.983 |
| maze | 0.000 | 0.000 | 0.366 |
| spirals | 0.044 | 0.137 | 0.968 |
| spots | 0.000 | 0.000 | 0.808 |
| worms | 0.011 | 0.111 | 0.833 |

Over all samples the median is 0.118. Eight samples are above 0.9: six
gliders snapshots, and spirals trajectories 128 and 144 at t = 50, where a
few seeded spots sit on an empty background. The background is continuous
low-amplitude values with small negative undershoots, not a fill value: the
modal value covers at most a handful of cells. The index records
`near_zero_fraction`, `negative_values` and `zero_values` per sample.

## Conversion

Bytes `[offset, offset + 65536)` of the pinned file are exactly one C-order
(128, 128) F32LE slab `/t0_fields/B[trajectory, t, :, :]`. They are written
unchanged as one raw little-endian float32 sample with axes (x, y), y
fastest. Nothing is clipped, rescaled, transposed or resampled.

Index rows carry:

- source and layout: regime, F, k, trajectory, time_index, sim_time, source
  URL, LFS sha256, HDF5 slice, byte offset
- statistics: min/max from the stored float32 values, mean, distinct count,
  mode and its count, zero, negative and near-zero counts, SHA-256, and the
  relative MAD to the previous kept snapshot

## Validation

- `download.sh`
  - Checks the live revision API: sha, ungated, CC BY 4.0, 18 HDF5 files.
  - Checks the tree API: sizes, LFS sha256 and xet hashes.
  - Checks the card: SHA-256, license line, and the stationary-list parse,
    which must give 70 gliders and 4 spirals entries.
  - Requires HTTP 206 with an exact `Content-Range` and the pinned identity
    in the response chain, with byte-granular resume.
  - Validates each file's HDF5 layout (shape, dtype, contiguous, no filters,
    addresses, time lattice, extents, F/k vs the file name, n_trajectories).
  - Checks every snapshot: finite, and within [-0.05, 1.05].
- `build.sh`
  - Runs `scripts/selftest_gs_b.py`. It builds a hand-written synthetic Well
    HDF5 file and checks that slabs are decoded correctly. It confirms that
    corrupt checksum, filter, dtype, chunked layout, address, shape, time
    order, F scalar and n_trajectories are each rejected. It also tests the
    card parser, the plan, the snapshot, liveness, mode and near-duplicate
    rules, and the header checks.
  - Then derives the selection, applies the liveness and near-duplicate
    rules, enforces the emitted-sample floors (live, modal value ≤ 1% of
    cells, no duplicates), and writes the samples, `samples.jsonl` and
    `ingest_stats.json`.
- `verify.sh`
  - Re-derives everything from the downloads and byte-compares each sample
    with its fetched range.
  - Recomputes the statistics through two decode paths (array and struct).
  - Rejects extra files, duplicates, degenerate samples, decision drift and
    mismatched manifest totals.

## Questionable points

- **zlsim is borderline.** `zlsim.py gate` returns verdict OK (not
  redundant), with own ratio 1.266. The nearest family is downstream
  `eht_visibility_real_f32` (and its local mirror), at distance 0.0347
  (threshold 0.05) and compression loss 0.0301 (threshold 0.03). That misses
  the redundancy test by 0.0001 on loss. The next nearest are GenCast
  conditioning weights (0.058 / 0.011), downstream gas_feat (0.059 / 0.018)
  and ARNI room impulse responses (0.059 / 0.013). Neither
  `pdebench_2d_cfd_turb_m1_density_f32` nor
  `the_well_post_neutron_star_merger_density_f32` is among the 10 nearest.
  Like most native float32 physics fields, the bytes are hard to compress
  (ratio about 1.27), so the fingerprint is close to other float32
  material with high-entropy mantissas.
- **Regime bundling.** See Homogeneity above; a one-regime fallback exists.
- **Gliders is under-represented** (25 trajectories, 200 samples), because
  most of its Gaussian-cluster trajectories die out.
- **Bubbles is nearly static** late in many trajectories. The near-duplicate
  rule removed 40 snapshots, but kept neighbours can still differ by only
  just over 1e-3 of the range.

## Run

```bash
bash staging/the_well_gray_scott_reaction_diffusion_b_f32/download.sh
bash staging/the_well_gray_scott_reaction_diffusion_b_f32/build.sh
bash staging/the_well_gray_scott_reaction_diffusion_b_f32/verify.sh
```

Logs go to `$DATA_DIR/logs/the_well_gray_scott_reaction_diffusion_b_f32/`.
