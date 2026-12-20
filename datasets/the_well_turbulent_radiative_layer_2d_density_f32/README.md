# The Well Turbulent Radiative Mixing Layer 2-D Gas-Density Frames Float32

Native IEEE float32 128 × 384 frames of the gas mass density rho(x, y, t) of a
2-D radiative turbulent mixing layer. They come from The Well
`turbulent_radiative_layer_2D` dataset (Polymathic AI; data by D. Fielding,
Flatiron Institute / Cornell). Athena++ solves the compressible Euler
equations with an energy sink −E / t_cool. In the setup, cold dense gas
(rho ≈ 100, y < 0) sits below hot dilute gas (rho ≈ 1) and the two layers move
relative to each other at subsonic speed. Small-scale noise, with a seed that
varies between runs, triggers the Kelvin-Helmholtz instability. Mixed gas at
intermediate temperatures cools fast, which drives a mass flux from the hot
phase to the cold phase. The domain is x ∈ [−0.5, 0.5] (periodic, 128 nodes)
by y ∈ [−1, 2] (zero-gradient, 384 nodes). There are 101 saved steps, every
1.597033 time units.

- Source: <https://huggingface.co/datasets/polymathic-ai/turbulent_radiative_layer_2D>,
  at pinned revision `2ee7756575ff6f90981d0308cbcb6a2ab5995bdc`.
- License: CC BY 4.0. The pinned card's YAML front matter has
  `license: cc-by-4.0` (card SHA-256 pinned). The HF API has
  `cardData.license = cc-by-4.0` and the tag `license:cc-by-4.0`, and the
  repository is neither gated nor private. Cite The Well (arXiv:2412.00568)
  and Fielding, Ostriker, Bryan & Jermyn, ApJL 894, L24 (2020).
- Sample: one saved step of `/t0_fields/density[traj, t, :, :]`. That is
  49,152 float32 values (196,608 bytes), C order (x rows, y fastest), with
  bytes copied unchanged.

## Scope

- **Files.** All 9 train HDF5 files are used, one per cooling time
  t_cool ∈ {0.03, 0.06, 0.10, 0.18, 0.32, 0.56, 1.00, 1.78, 3.16}, each shaped
  (8 trajectories, 101 steps, 128, 384). That makes 72 trajectories. The
  valid and test files (1 trajectory per t_cool each) are not used.
  `sources.tsv` pins each file's size (654,311,424 bytes), LFS sha256, xet
  hash and t_cool.
- **Homogeneity.** Every run uses the same code, grid, initial tanh profile
  and 100× density contrast. t_cool is the dataset's designed parameter sweep
  of one generation process, so it is kept as per-sample metadata (`tcool` in
  the index, from the root attribute and `/scalars/tcool`). It is not used to
  split the data into families. Only the density field is emitted. Pressure
  and velocity are separate quantities and are never fetched.
- **Selection.** Trajectory k of file i contributes 10 saved steps,
  t = 1 + 10 m + ((3 i + k) mod 10) for m = 0..9. That gives 720 planned
  frames and uses every step from 1 to 100 somewhere in the recipe. t = 0 is
  never used: it is the analytic profile with 8 distinct values, identical in
  every run.
- **Seed sharing.** Probes showed that trajectory k carries the same noise
  seed in all 9 t_cool files. The turbulent anomaly correlation between
  t_cool = 0.03 and 3.16 for traj 0 is 0.958 at t = 1, 0.75 at t = 5, and 0.94
  at t = 10 for t_cool 1.00 against 3.16. Different seeds correlate at about
  0.06–0.08. The stagger multiplier 3 is coprime with 10, so the 9 files of
  one seed get 9 different step offsets. Files whose offsets differ by a
  single step are at least 3 t_cool levels apart. Any near-copies that remain
  are removed by the rule below.
- **Scope rule** (build and verify). A frame is emitted only if it has at
  least 8,192 distinct float32 values. Probe frames had 32,600–48,600. Every
  emitted frame must also have a modal bit pattern covering at most 1% of
  cells (probes: at most 19 of 49,152).
- **Near-duplicate rule** (build and verify). Every frame shares the same
  layering (bottom third cold and dense, top two thirds hot and dilute). That
  makes a plain block-mean correlation exceed 0.97 for any pair of frames, so
  plain correlation is useless here. The fingerprint is instead the
  turbulent anomaly. Take the 16 × 48 grid of 8 × 8 block means of
  log10(rho), subtract the mean over the 16 x blocks of each y block column
  (the horizontally averaged profile), then centre and L2-normalise.
  Candidates are processed in order of file index, trajectory and time. A
  candidate is dropped if its Pearson correlation with any frame already
  emitted is ≥ 0.95. A zero-norm fingerprint (a frame that is pure profile)
  is dropped as degenerate. Drops and the largest correlation among kept
  frames are recorded in `filtered/<id>/ingest_stats.json`, and verify.sh
  re-derives them.

## Byte character (probes)

The density is bimodal. About 2/3 of cells sit at rho ≈ 0.8–1.0 (hot phase)
and about 1/3 at rho ≈ 80–105 (cold phase). A thin, turbulent interface
population lies in between: 0.06–7% of cells fall in 3 < rho < 30 in a
synthetic dry run built from probe frames. Within both plateaus, every cell
carries real turbulent or noise variation, not ulp noise. Range-read frames
compressed with xz at 1.58–2.03×.

The breadth check (`zlsim.py gate`, Strict v2) on 12 probe frames returned
**OK**. The nearest family was `zenodo_starlink_irtt_rtt_i32` receive delay
at fdist 0.199 (threshold 0.15), with d_bf 0.43. The production gap was
−8.2%. The accepted `the_well_rayleigh_taylor_3d_density_f32` (a two-plateau
density) and `pdebench_2d_cfd_turb_m1_density_f32` were not among the 10
nearest families.

On the realized 717-frame output the gate again returned **OK**. Own trained
ratio 2.26 (top op `zl.delta_int`), production geomean 2.00 (gap −9.3%). The
nearest family was `noaa_nos_sfbofs_fvcom_salinity_f32` at fdist 0.208 (d_bf
0.28, c_top3 0.36), then the Starlink IRTT receive delay at 0.218. No
redundant series, sibling clones, fill or interleave warnings.

## Files

- `download.sh` validates the live revision, tree and card. For each file it
  fetches two metadata ranges (0–65535 and 8392704–8395671), re-derives and
  validates the HDF5 layout, and fetches the 80 planned frames as exact
  HTTP 206 ranges. Each response must carry the file's pinned LFS sha256 or
  xet hash, and each frame is checked as plausible: finite, in (0.05, 1000),
  both phases present, not constant. The expected download is about 142.2 MB
  (720 × 196,608 bytes of frames, plus 9 × 68,504 bytes of metadata, plus
  about 19 KB of API and card JSON).
- `build.sh` runs the parser self-test (a synthetic non-square HDF5 file,
  targeted corruptions, plan, scope, near-duplicate and header checks). It
  then emits `samples/<id>/trl2d_density_f32/tcool<T>_traj<k>_t<ttt>.bin`,
  the index and the ingest stats, using local files only.
- `verify.sh` re-parses everything and re-derives all decisions. It
  byte-compares samples with the downloads and recomputes statistics through
  a second decode path. It also runs an independent second fingerprint
  implementation (natural log, struct decode) over all pairs, rejects
  duplicates, extras and degenerate samples, and checks manifest totals.
- `scripts/well_h5.py` is the stdlib HDF5 metadata reader, unchanged from
  the accepted Well recipes. `scripts/trl_density.py` holds the recipe logic
  and `scripts/selftest_trl_density.py` the self-test.

## Notes

- The index min/max are the stored float32 values.
- Realized build: 717 of 720 planned frames (140,967,936 bytes, 35,241,984
  values). None was out of scope. The near-duplicate rule dropped 3 early
  frames: t_cool 1.78 traj 1 t 3 (corr 0.995 with t_cool 0.32 traj 0 t 3),
  t_cool 3.16 traj 6 t 1 (0.999 with t_cool 0.56 traj 5 t 1) and t_cool 3.16
  traj 7 t 2 (0.999 with t_cool 0.56 traj 6 t 2). So seed sharing does not
  always follow the trajectory index; the fingerprint rule catches it anyway.
  The largest anomaly correlation among kept frames is 0.883. All 100 steps
  1..100 and all 9 t_cool values are represented; distinct values per frame
  range 26,400..48,959 (median 42,421) and global range 0.343..155.19.
