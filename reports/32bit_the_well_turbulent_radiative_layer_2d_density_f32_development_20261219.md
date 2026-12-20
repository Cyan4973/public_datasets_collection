# The Well turbulent radiative mixing layer 2-D density float32 development

## Outcome

Accepted `the_well_turbulent_radiative_layer_2d_density_f32`. The recipe collects native float32 gas-density frames from The Well `turbulent_radiative_layer_2D` dataset (Polymathic AI; simulations by D. Fielding).

The system is a 2-D Athena++ Kelvin-Helmholtz shear layer: cold, dense gas (rho ≈ 100) sits below hot, dilute gas (rho ≈ 1). Gas mixed to intermediate temperatures cools radiatively, which drives a mass flux from the hot phase into the cold phase.

This is the sixth Well family in the corpus. The physical system, solver and value regime differ from the other five:
- the Rayleigh-Taylor 3-D density,
- the post-neutron-star merger density,
- Gray-Scott,
- acoustic scattering,
- active matter.

## Source and rights

- **Source:** <https://huggingface.co/datasets/polymathic-ai/turbulent_radiative_layer_2D>, pinned at revision `2ee7756575ff6f90981d0308cbcb6a2ab5995bdc`.
- **Files used:** the 9 train HDF5 files `data/train/turbulent_radiative_layer_tcool_<t>.hdf5`, one per t_cool ∈ {0.03, 0.06, 0.10, 0.18, 0.32, 0.56, 1.00, 1.78, 3.16}.
  - Each file is 654,311,424 bytes, with 8 trajectories × 101 steps.
  - `sources.tsv` pins each file's LFS sha256 and xet hash.
- **License:** CC BY 4.0.
  - The pinned dataset card (sha256 `53aadbad…`) declares `license: cc-by-4.0` in its YAML front matter.
  - The HF API reports `cardData.license = cc-by-4.0` and the tag `license:cc-by-4.0`. The repository is neither gated nor private.
  - `download.sh` re-checks all of these live.
- **Citations:** The Well (arXiv:2412.00568) and Fielding et al. 2020, ApJL 894, L24.

## Shape and conversion

- **Natural record:** one saved time step `/t0_fields/density[traj, t, :, :]`. That is 128 (x, periodic) × 384 (y), 49,152 float32 values or 196,608 bytes, in C order with y fastest.
- **Download:** range-only. Each file gets two HDF5 metadata ranges, then exact HTTP 206 frame ranges.
  - Each response must carry the file's pinned LFS sha256 or xet hash.
  - The stdlib reader `well_h5.py` (same logic as the accepted Well recipes) re-derives the density address and shape from each file's own layout message. It also requires the dataset to be contiguous, unfiltered F32LE.
- **Selection:** trajectory k of file i contributes t = 1 + 10m + ((3i + k) mod 10), for m = 0..9.
  - That is 720 planned frames, and together they use every step from 1 to 100.
  - t = 0, the analytic profile, is never used.
- **Near-duplicate rule:** the fingerprint is the turbulent anomaly. Take the 16 × 48 grid of 8 × 8 block means of log10 rho, subtract each y-column's x-mean, then centre and normalise.
  - A frame is dropped at Pearson correlation ≥ 0.95 against any frame already emitted.
  - Plain correlation is above 0.97 for every pair because all frames share the same layering, which is why the anomaly is used.
- **Bytes written:** copied unchanged, with no rescale or log. Index min/max come from the stored float32 values.

## Accepted output

| Item | Value |
|---|---|
| Planned frames | 720 |
| Out of scope (fewer than 8,192 distinct values) | 0 |
| Dropped as near-duplicates | 3 (t_cool 1.78 traj 1 t 3, corr 0.995; t_cool 3.16 traj 6 t 1, corr 0.999; t_cool 3.16 traj 7 t 2, corr 0.999) |
| Primary samples | 717 |
| Primary values | 35,241,984 |
| Primary bytes | 140,967,936 |
| Sample size | 49,152 values (all samples) |
| Coverage | 9/9 t_cool values (78–80 frames each), 72/72 trajectories, 100/100 time steps |
| Distinct values per frame | min 26,400, median 42,421, max 48,959 |
| Max modal-value count | 30 of 49,152 |
| Global range | 0.3427 – 155.19 |
| Max anomaly correlation among kept frames | 0.882861 |
| Realized download | 142,403,743 bytes |
| Aggregate SHA-256 | `a0b8630e826a9f48b414c640d0f0557ddff10d6951ee9ccb7a473716457b4d27` |

**Strict v2:** OK.
- Own best ratio 2.26 (top op `zl.delta_int`), production gap −9.33%.
- Nearest family is `noaa_nos_sfbofs_fvcom_salinity_f32` at fdist 0.208 (d_bf 0.28, c_top3 0.36).
- No redundant series, sibling clones, fill or interleave warnings.

## Judge checks

- **Gate:** I ran `gate.py`: PASS with no warnings.
- **Verify:** I ran `verify.sh`: verify_ok in 36 s.
  - The all-pairs scan covered 256,686 pairs, max 0.882861 (t_cool 0.56 traj 5 t 11 against t_cool 3.16 traj 6 t 11).
  - The aggregate sha matches the one above.
- **Local-only build:** `build.sh` and `verify.sh` call only local Python. No script contains network or credential code.
- **HDF5 reader:** `well_h5.py` differs from `datasets/the_well_active_matter_concentration_f32/scripts/well_h5.py` only in its docstring.
- **Bytes:** I decoded 8 frames with struct, spanning t_cool 0.03–3.16 and t 1–100.
  - All values are positive, with IEEE binary32 exponents 126–133.
  - All 256 low-byte values appear and 32k–49k values per frame are distinct, so the width is honest.
  - Rows are cold (~70–103) for y index 0–127 and hot (~0.8–1.0) above, with a thin mixed interface between them.
- **Raw near-duplicates:** I compared all 780 pairs of early frames (t ≤ 6) at the raw level.
  - At most 51% of cells agree within 0.1% (median 2%), and at most 3 values are exactly equal.
  - Joint zlib compression saves 0.13%.
  - The highest-correlation kept pair has no zlib joint gain.
- **Homogeneity:** grouped by t_cool and time, hot plateau medians run 0.78–1.19, cold plateau medians 69–100, and zlib ratios 1.15–1.49.
  - All t_cool values start on the same 1/100 lattice and drift continuously, with overlapping ranges.
  - So t_cool is a designed continuous sweep of one process. It is not the discrete plateau-lattice split that led RT 3D to keep only At = 0.25.
- **Rights:** I read the downloaded card and `revision.json`. Both show CC BY 4.0, ungated and public.
- **Novelty:** `novelty.py` had to be run through a /tmp wrapper because a malformed URL in another recipe crashes its URL parser.
  - It found no turbulent-radiative-layer recipe, registry row or downstream match.
  - sim_fluid_field has 5 members, so this is new content in a known modality.
- **Documentation nit, not blocking:** the manifest `filtering` text and the `trl_density.py` comments still say that trajectory k shares its noise seed across all t_cool files. The realized drops show the mapping is sometimes permuted; the README Notes correct this. The near-duplicate rule removed the resulting same-time collisions either way.
