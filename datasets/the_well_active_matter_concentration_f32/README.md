# The Well Active Matter Particle-Concentration Frames Float32

Native IEEE float32 256 × 256 frames of the number concentration c(x, y, t)
of rod-like active swimmers. They come from The Well `active_matter` dataset
(Polymathic AI; data by S. Maddu, S. Weady and M. Shelley, Flatiron
Institute). The simulations solve a Doi-Onsager / Saintillan-Shelley kinetic
continuum theory of an active suspension in Stokes flow. The fields are
concentration c, orientation tensor D, Stokes velocity u and strain rate E.
The solver is pseudo-spectral, runs in double precision on an A100 GPU, and
uses a periodic 10 × 10 box with dt = 3.9e-4. The output is saved every 0.25
over t ∈ [0, 20] (81 saved steps) and stored as float32.

- Source: <https://huggingface.co/datasets/polymathic-ai/active_matter>, at
  pinned revision `dc3e9135a75b4e5a0d979086219fc97fe668f7a3`.
- License: CC BY 4.0. The pinned card's YAML front matter has
  `license: cc-by-4.0`. The HF API has `cardData.license` and the tag
  `license:cc-by-4.0`, and the repository is not gated. Cite The Well
  (arXiv:2412.00568) and Maddu, Weady & Shelley, J. Comput. Phys. 504, 112869
  (2024).
- Sample: one saved step of `/t0_fields/concentration[traj, t, :, :]`. That is
  65,536 float32 values (262,144 bytes), C order, y fastest, with bytes copied
  unchanged.

## Scope

- **Files.** All 45 train HDF5 files are used: the full grid of
  zeta ∈ {1, 3, …, 17} (alignment) × alpha ∈ {−1, …, −5} (active dipole
  strength), with L = 10 and beta = 0.8. Together they hold 175 trajectories
  (1–5 per file; the valid and test files hold the rest). `sources.tsv` pins
  each file's size, LFS sha256, xet hash, zeta, alpha and trajectory count.
- **Selection.** Trajectory k of file i contributes 6 saved steps,
  t = 10 + 12 m + 2 ((i + k) mod 6) for m = 0..5. That covers all 36 even
  steps from 10 to 80 and gives 1,050 planned frames.
- **Early steps excluded.** Steps < 10 are never used. The card says c starts
  at exactly 1, but the stored t = 0 frames are not uniform (std about 1e-2).
  They come from a few shared initial states: the t = 0 frames of different
  parameter files are byte-identical. Excluding steps < 10 is not enough to
  separate them: runs that share an initial state still carry the same
  pattern at t = 10 and beyond, only at a different amplitude. For example,
  zeta 1 / alpha −1 traj 0 and zeta 3 / alpha −1 traj 1 at t = 10 have a
  full-resolution correlation of 0.996 (relative L1 of block means 0.085).
  The scale-invariant near-duplicate rule below removes these copies.
- **Scope rule** (build and verify). A frame is emitted only if it has at
  least 8,192 distinct float32 values and at most 1% of its cells are exactly
  1.0. Fluctuations decay over time in damped runs (low zeta, or large |alpha|
  at high zeta). Probes found about 5,400–5,900 distinct values at t = 80 for
  zeta 1 / alpha −1, zeta 1 / alpha −5 and zeta 17 / alpha −5 (std about 1e-4),
  so those frames are dropped. Active-turbulence runs such as zeta 17 / alpha
  −1 keep a std of 1.8e-3 at t = 80.
- **Near-duplicate rule** (build and verify). Each frame gets a fingerprint:
  the 32 × 32 block means (8 × 8 cells each) of (c − 1), with the mean
  subtracted and then L2-normalised. The dot product of two fingerprints is
  their Pearson pattern correlation, so the rule ignores amplitude.
  Candidates are processed in order of file index, trajectory and time. A
  candidate is dropped if its correlation with any frame already emitted is
  ≥ 0.95, whatever the file, trajectory or step. A frame whose fingerprint
  has zero norm would be dropped as degenerate; none occurs. The rule targets
  two sources of amplitude-scaled near-copies:
  - shared initial states across parameter files (for example zeta 11 /
    alpha −1 traj 1 t = 14 against zeta 13 / alpha −1 traj 2 t = 14);
  - frozen patterns that only decay in strongly damped runs (zeta 1 /
    alpha −1 traj 0: t = 22 and t = 34 correlate 0.998 and 0.994 with t = 10).
  An earlier version used relative L1 distance of the unnormalised
  fingerprints within one step. Because it was sensitive to amplitude, it
  caught only 1 frame.
- **Recorded decisions.** Both rules' drops are recorded per file in
  `ingest_stats.json`. Near-duplicate drops list the trajectory, step,
  correlation (6 d.p.) and nearest emitted sample. The file also records the
  maximum pairwise correlation among kept frames. `verify.sh` re-derives all
  of these and compares them. As a separate check, it recomputes every
  emitted fingerprint through a second decode path and scans all
  254,541 pairs, failing if any pair reaches 0.95.
- **Not fetched.** The velocity field and the D and E tensors are never
  fetched.

Realized counts are written by `build.sh` into `ingest_stats.json`, and the
manifest totals must match them.

**Realized output** (rebuild with the correlation rule, 2026-11-30):

- **Frames.** 714 of 1,050 planned frames were kept, 187,170,816 bytes in
  total (46,792,704 float32 values). 266 were dropped by the scope rule
  (mostly late, decayed frames) and 70 by the near-duplicate rule. The
  near-duplicate drops break down as follows:
  - 64 had their nearest match in another parameter file (shared initial
    states) and 6 in an earlier step of the same trajectory (frozen
    patterns);
  - by zeta: 14 at zeta 15, 12 at zeta 1, 11 at zeta 13, and 1–7 for each
    other zeta;
  - by step: mostly early, with 6 each at steps 10–18;
  - dropped correlations ranged from 0.950 to 0.999.
  The maximum pairwise correlation among kept frames is 0.9499.
- **Coverage.** Frames come from 165 of the 175 trajectories, all 45
  parameter sets and all 36 time indices. Steps 10–28 have 19–26 frames
  each, and steps 78 and 80 have 8 and 10.
- **Values.** The global range is [0.98607, 1.01596]. Per-frame std runs
  from 1.3e-4 to 6.4e-3 (median 7.4e-4). Distinct values per frame run from
  8,199 to 57,434 (median 28,768). At most 27 cells per frame are exactly
  1.0, and the modal value covers at most 51 cells.
- **Per parameter set.** Each (zeta, alpha) set has 4–26 frames; the
  smallest are zeta 11 / alpha −4 (4), zeta 15 / alpha −5 (5) and zeta 15 /
  alpha −1 (6). Every set spans roughly the same std band, about 1.3e-4–4e-4
  at the low end up to 1.6e-3–6.4e-3. Max |c − 1| per set runs from 0.0037
  (zeta 11 / alpha −4, zeta 15 / alpha −1) to 0.016 (zeta 13 / alpha −1,
  zeta 15 / alpha −2, zeta 17 / alpha −3). The amplitude is driven by elapsed
  time more than by the parameters. `ingest_stats.json` (`per_parameter_set`)
  holds the full table.

## Homogeneity

The family is one model and one solver, with one field and one unit: the
number density normalised to mean exactly 1, which the solver conserves.
Every frame uses the same 256² periodic lattice, the same box and the same
save interval. zeta and alpha change the fluctuation amplitude (std from
1.3e-4 to 6.4e-3 in the emitted frames) and the pattern scale, but not the quantity or the
lattice. Every frame is a narrow band around 1 that straddles the 1.0 binade
boundary. Values below 1 have an ulp of 6e-8 and values above 1 have an ulp
of 1.2e-7. `ingest_stats.json` reports per-parameter-set min, max and std
ranges. If a tighter regime is wanted, a fallback is to keep one zeta row.

## Novelty

`novelty.py --terms "active matter"` finds no hit in local recipes, the
registry or the downstream corpus. The Well is already used by three
accepted recipes, but for different physics and different number regimes:

- post-neutron-star-merger GRMHD density spans decades;
- Gray-Scott B concentration lies in [0, 1] and has plateaus;
- acoustic-maze pressure is signed and has exact zeros.

This candidate is a mean-1 narrow-band field. Its upper two bytes are
nearly fixed (0x3F7F… / 0x3F80…), and the information sits in the lower
mantissa. The kind of novelty is new physics and a new quantity from a known
archive.

## Pipeline

1. `download.sh`
   - Checks the live revision API (sha, ungated, CC BY 4.0, 82 HDF5 files,
     with train = sources.tsv), the tree API (size, LFS sha256, xet hash) and
     the card (SHA-256 and license line).
   - For each file, fetches bytes 0–65535 and 8392704–8395599 as exact HTTP
     206 ranges that carry the pinned identity, with byte-granular resume.
   - Validates the layout: the concentration, velocity, D and E shapes, F32LE,
     contiguous layout class 1, no filters, no overlap, and concentration at
     address 16,777,216. It also checks that time = 0.25 i exactly, that x and
     y form the lattice 0..10, and that n_trajectories / zeta / alpha / L in
     the root attributes and `/scalars` match `sources.tsv` and the file name.
   - Fetches each planned 262,144-byte frame and checks it: finite, values in
     (0, 2), mean 1 ± 1e-3, not constant.
2. `build.sh`
   - Runs `scripts/selftest_am_c.py` (a synthetic HDF5 file plus 14 targeted
     corruptions, the plan on the pinned sources, the frame, scope, mode and
     near-duplicate rules (a 0.5× amplitude-scaled copy and a noisy scaled copy must be dropped; a sign-flipped field, an independent field and white noise must be kept), and the header checks).
   - Then re-derives everything from local files and writes the samples,
     `samples.jsonl` and `ingest_stats.json`.
3. `verify.sh`
   - Re-derives the selection and all decisions and byte-compares each sample
     with its fetched range.
   - Recomputes the statistics through two decode paths (array and struct).
   - Rejects extra files, duplicates, low-distinct or constant frames, any
     emitted pair with pattern correlation ≥ 0.95 (independent all-pairs
     scan), and mismatched manifest totals.

The index fields are the protocol fields plus zeta, alpha, file index,
trajectory, time index, simulation time, source URL, LFS sha256, HDF5 slice
and byte offset. They also include statistics computed from the stored
float32 values: min/max, mean, std, max |c − 1|, distinct count, mode and its
count, exact-ones count, below-one fraction and SHA-256.

The download is about 278.4 MB (realized: 278,657,242 bytes): 1,050 × 262,144 bytes of frames, plus
45 × 68,432 bytes of metadata ranges, plus about 40 KB of API and card files.

## Questionable points

- **Low-amplitude frames.** These frames carry roughly 13–16 effective bits:
  a std of about 1e-4–1e-3 around 1, measured in ulps of 6e-8 to 1.2e-7. They
  are genuine double-to-float32 output rather than codes, but the scope rule
  removes the most collapsed ones.
- **Shared initial states.** Runs that share an initial state are scaled
  near-copies of each other for many saved steps. The correlation rule caps
  any emitted pair below 0.95 block-mean correlation, but 113 emitted pairs
  lie between 0.90 and 0.95 (and 586 between 0.80 and 0.90). That is still more redundancy than fully independent
  runs would have.
- **Uneven per-set counts.** After both rules, frames per parameter set
  range from 4 to 26, and late steps are under-represented.
- **Possible overlap with a Rayleigh-Taylor candidate.** A concurrent The
  Well RT candidate also has near-1 plateaus. It is 3-D and bimodal
  (0.6 / 1.0), while this family is a 2-D unimodal band at 1 ± 0.016 (per-frame std 1.3e-4 to 6.4e-3).

## Run

```bash
bash staging/the_well_active_matter_concentration_f32/download.sh
bash staging/the_well_active_matter_concentration_f32/build.sh
bash staging/the_well_active_matter_concentration_f32/verify.sh
```

Logs go to `$DATA_DIR/logs/the_well_active_matter_concentration_f32/`.
