# The Well active-matter concentration float32 development

## Outcome

Accepted `the_well_active_matter_concentration_f32` after one repair cycle. The recipe emits native IEEE float32 snapshots of the number concentration c(x, y, t). The field comes from The Well `active_matter` simulations: a Doi-Onsager / Saintillan-Shelley kinetic continuum theory of rod-like active swimmers in Stokes flow, by Maddu, Weady and Shelley at the Flatiron Institute.

The family is distinct from the four accepted Well recipes:
- post-neutron-star-merger GRMHD density spans decades;
- Gray-Scott B lies in [0, 1] with plateaus;
- acoustic-maze pressure is signed with exact zeros;
- Rayleigh-Taylor 3-D density is bimodal at 0.6 / 1.0.

This field is a mean-1 narrow band (sd 1.3e-4 to 6.4e-3) that straddles the 1.0 exponent boundary, and its information sits in the low mantissa bytes.

**The repair.** The first build used a relative-L1 near-duplicate rule. It was sensitive to amplitude and dropped only 1 frame, which left amplitude-scaled copies of the same pattern. The copies came from two sources: initial states shared across parameter files, and frozen patterns that only decay in zeta = 1 runs. The repair replaced it with a Pearson correlation rule on centred, L2-normalised 32×32 block-mean fingerprints. A frame is dropped at ≥ 0.95 against any frame already emitted, in any file, trajectory or step. verify also runs an independent all-pairs scan.

## Source and rights

- Source: Hugging Face `polymathic-ai/active_matter` at revision `dc3e9135a75b4e5a0d979086219fc97fe668f7a3`, ungated and public.
- Files used: all 45 train HDF5 files. These form the full zeta ∈ {1, 3, …, 17} × alpha ∈ {−1, …, −5} grid at L = 10: 175 trajectories, 42,521,853,952 bytes upstream. Each file's size, LFS sha256 and xet hash are pinned in `sources.tsv`.
- License: CC BY 4.0. The pinned dataset card (SHA-256 `94c99b85…7683`) declares `license: cc-by-4.0` in its YAML front matter. The revision API reports `cardData.license = cc-by-4.0` and the tag `license:cc-by-4.0`. download.sh re-checks all three.
- Attribution: The Well (arXiv:2412.00568) and Maddu, Weady & Shelley, J. Comput. Phys. 504, 112869 (2024).

## Shape and conversion

**Natural record.** One saved time step of `/t0_fields/concentration[traj, t, :, :]`: 256 × 256 = 65,536 float32 values (262,144 B), C order with y fastest.

**Layout check.** Per file, download.sh range-fetches two metadata ranges (bytes 0–65,535 and 8,392,704–8,395,599). A stdlib HDF5 reader, copied from the accepted acoustic-maze recipe, then re-derives:
- the contiguous, unfiltered F32LE layout at address 16,777,216;
- the shapes of the concentration, velocity, D and E fields, with no overlap;
- time = 0.25 i and the 0..10 lattice;
- n_trajectories, zeta, alpha and L, checked against the root attributes, `/scalars` and the file name.

**Frames.** Each frame is an exact HTTP 206 range carrying the file's pinned identity. It is written unchanged, with no rescaling. Velocity, D and E are never fetched.

**Selection.** Trajectory k of file i takes saved steps 10 + 12m + 2((i + k) mod 6), m = 0..5. That gives 1,050 planned frames over all 36 even steps 10–80. Steps < 10 are excluded because the t = 0 states are shared across files.

**Scope rule.** A frame is kept only if it has at least 8,192 distinct values and at most 1% of its cells are exactly 1.0. This dropped 266 collapsed late frames, with std 1.9e-7 to 1.6e-4.

**Near-duplicate rule.** Pattern correlation ≥ 0.95 against any emitted frame dropped 70 frames, with correlations 0.950–0.999. 64 of them matched another trajectory (shared initial states) and 6 an earlier step of the same trajectory (frozen, decaying patterns).

## Accepted output

| | |
|---|---|
| Planned frames | 1,050 |
| Dropped by the scope rule | 266 |
| Dropped by the near-duplicate rule | 70 |
| Degenerate fingerprints | 0 |
| Primary samples | 714 |
| Primary values | 46,792,704 |
| Primary bytes | 187,170,816 |
| Sample size | 65,536 values (262,144 B), all samples |
| Coverage | 45 / 45 parameter sets (4–26 frames each); 165 / 175 trajectories; 36 / 36 steps (8–26 frames each) |
| Global range | [0.986066, 1.015961] |
| Per-frame std | 1.30e-4 to 6.39e-3 (median 7.45e-4) |
| Distinct values per frame | 8,199 to 57,434 (median 28,768) |
| Exact ones per frame | ≤ 27 |
| Modal-value count | ≤ 51 |
| Maximum pairwise block correlation among kept frames | 0.949921 |
| Aggregate SHA-256 | `48bf83fd00b28e454fadd19d4606864499436ecc868649abc62813726f61f560` |
| Realized download | 278,657,242 bytes (1,050 frames plus 45 × 68,432 B of metadata, plus API and card JSON) |

## Judge checks

- **Gate.** `gate.py staging/the_well_active_matter_concentration_f32`: PASS, no warnings.
- **Verify.** I ran `verify.sh` myself. It re-derived all decisions, byte-compared every sample with its download and checked statistics through two decode paths. The all-pairs scan reported `pairwise_ok pairs=254541 max_correlation=0.949921`, and the final line was `verify_ok samples=714 bytes=187170816`.
- **Local only.** build.sh and verify.sh read only `.data/` files; curl appears only in download.sh, and there are no credentials. download.sh predates the driver's download run.
- **Byte checks** (struct, 10 samples including the extreme-std frames):
  - every mean is 1.000000000;
  - the upper 16 bits are 0x3F7E/7F/80;
  - mean trailing zeros are about 1.0, so the full mantissa is in use: native f32, not widened codes;
  - neighbour differences are 0.02–0.07 sd, and periodic wrap differences equal interior ones on both axes, so alignment and C order are correct.
- **Redundancy.**
  - I recomputed all 254,541 fingerprint correlations. The bulk centres near 0, the minimum is −0.80 (no sign-flipped copies) and 113 pairs lie in 0.90–0.95.
  - The closest kept pairs correlate 0.947–0.948 at full resolution, with a residual of 32% of sd after best scaling.
  - A circular-shift cross-correlation over 1,500 random cross-file pairs within ±4 steps found no shifted copy ≥ 0.95; the best was 0.917.
- **Rights.** Confirmed on the local pinned card and revision.json, for the same repository that hosts the HDF5 files.
- **Novelty and breadth.**
  - novelty.py: no term or type/instrument hits; only sibling Well repositories share the path.
  - zlsim verdict OK. The nearest family is downstream `usgs_geomag_xyz_minute_f32` at 0.0537 with 38% compression loss. The RT 3-D recipe was accepted before this measurement and is therefore not the nearest.
- **Residual weaknesses** (documented in the README, not blocking):
  - per-set counts are uneven (4–26 frames);
  - late steps are thinner;
  - low-amplitude frames carry about 13–16 effective bits;
  - some redundancy remains below the 0.95 threshold.
