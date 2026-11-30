# The Well Gray-Scott reaction-diffusion B-concentration float32 development

## Outcome

Accepted `the_well_gray_scott_reaction_diffusion_b_f32`, built from the pinned The Well repository `polymathic-ai/gray_scott_reaction_diffusion` at revision `913ef5679d5c4b4ccd6fcd52c055509dfbf190f9`.

This is the corpus's first reaction-diffusion (chemical-kinetics, Turing-pattern) field. It is distinct from the accepted `the_well_post_neutron_star_merger_density_f32` (GRMHD density on a log-spherical grid, from a different repository) and from `pdebench_2d_cfd_turb_m1_density_f32` (compressible Navier-Stokes density). Novelty kind: new quantity. Simulated 2-D PDE scalar fields already exist in the corpus; a reaction-diffusion concentration does not.

## Source and rights

- Source: Hugging Face dataset `polymathic-ai/gray_scott_reaction_diffusion`, the six train HDF5 files (one per regime). Each file is 21,021,851,648 bytes, pinned by LFS sha256 and xet hash in `sources.tsv`:
  - bubbles: `fc53a8d6…`
  - gliders: `b12aa07a…`
  - maze: `78344f11…`
  - spirals: `25db53d4…`
  - spots: `7a51b178…`
  - worms: `4aa508c1…`
- Generator: Chebfun stiff PDE integrator in MATLAB R2023a (Fourier spectral in space, ETDRK4 in time), by D. Fortunato (Flatiron Institute).
- License: CC BY 4.0, evidenced three ways:
  - the SHA-256-pinned dataset card (`80c8bd2a…7f680c96`) has `license: cc-by-4.0` in its YAML front matter;
  - the revision API reports `cardData.license = cc-by-4.0`;
  - the revision API carries the tag `license:cc-by-4.0`.
- The repository is ungated and public. `download.sh` re-checks all of the above live.
- Attribution: The Well (arXiv:2412.00568) and github.com/danfortunato/spectral-gray-scott.

## Shape and conversion

Each natural record is one saved time step of one trajectory: the full 128 × 128 periodic field of species B.

For each file, `download.sh` fetches two metadata ranges: bytes 0–65535 and 8392704–8397995. From them, a stdlib HDF5 reader (identical to the one in the accepted Well recipe) re-derives the `/t0_fields/B` layout and requires:
- shape (160, 1001, 128, 128), IEEE F32LE;
- contiguous storage, no filters, at address 10,519,314,432;
- a time axis 0, 10, …, 10000;
- x/y spanning [-1, 1];
- F/k equal to the values in the file name.

Each snapshot is then one 65,536-byte HTTP 206 range. Every range must carry the exact Content-Range and the pinned content identity. The snapshot is written unchanged as one little-endian float32 sample (axes x, y; y fastest). Nothing is clipped, rescaled or transposed, and field A is never emitted.

Selection:
- train split only;
- trajectories 0, 4, …, 156 per regime, minus trajectories the card lists as reaching a stationary state (15 gliders skipped);
- trajectory rank r takes t = 50 + 120m + 30(r mod 4), m = 0..7, giving 32 distinct time indices from 50 to 980.

Two data-driven rules, both re-derived by `verify.sh`:
- **Liveness rule:** a trajectory is emitted only if all 8 of its snapshots have max ≥ 0.05 and at least 50% distinct values. It dropped nothing.
- **Near-duplicate rule:** a snapshot is dropped if its mean absolute difference from the last kept snapshot is below 1e-3 of the value range. It dropped 40 bubbles snapshots.

## Accepted output

- Snapshots downloaded: 1,800 (118,891,293 bytes including metadata)
- Primary samples: 1,760 (65,536 bytes / 16,384 values each)
- Primary values: 28,835,840
- Primary bytes: 115,343,360
- Samples per regime:

| regime | samples |
|---|---|
| bubbles | 280 |
| gliders | 200 |
| maze | 320 |
| spirals | 320 |
| spots | 320 |
| worms | 320 |

- Trajectories: 245
- Distinct time indices: 32
- Value range: [-0.0018525, 0.6516677]
- Distinct values per sample: 16,367–16,384 (median 16,381)
- Maximum modal count: 3
- Exact zeros: 0
- Share of cells with |B| < 1e-3: median 0.118, maximum 0.983 (gliders)
- Aggregate SHA-256: `a25a9a13ecfe2c79b211e9d3fcf75f0fc7a02c77fe5bf83aee4301b27815306b`
- zlsim: verdict OK, own ratio 1.266. Nearest is downstream `eht_visibility_real_f32` (distance 0.0347, loss 0.0301); its local copy has the same distance but loss 0.0504.

## Judge checks

- **Gate:** `gate.py` re-run, PASS with no warnings.
- **Verify:** `verify.sh` re-run, `verify_ok samples=1760 bytes=115343360`, with the aggregate hash above.
- **Logs:** the download log shows meta validation, layout_ok for all six files and 1,800 snapshots, with no discarded responses. `build.sh` has no network code.
- **Bytes:** inspected with stdlib struct on 24 random samples across all regimes. The data are continuous float32 that uses the top byte (no widened codes). Neighbour differences are 0.2–0.4× those of shuffled pairs. Periodic seam differences match interior differences. Consecutive in-trajectory snapshots are far closer than cross-trajectory ones in maze, worms and bubbles, which confirms the offset mapping. ASCII renders show the expected labyrinth, spot, spiral and bubble morphologies. The near-zero background in sparse gliders fields is a continuous 1e-10..1e-4 spectral tail, not fill.
- **Rights:** opened the pinned card and `revision.json` myself and confirmed CC BY 4.0, ungated and public. No credentials in any script.
- **Novelty:** `novelty.py` URL, term (gray-scott, reaction-diffusion, turing, diff-react, fitzhugh, allen-cahn, pdebench), vocabulary and breadth-key checks. No reaction-diffusion family exists locally, in the registry or downstream.
- **Homogeneity:** one quantity, solver, grid, diffusion pair and time lattice. The regimes differ only in (F, k), and per-regime maxima agree within 1.6×.
- **Residual weaknesses (not blocking):**
  - Bubbles stays fairly static: 32 kept snapshots (1.8% of the family) have a rel-MAD to their predecessor below 2e-3.
  - Gliders is smaller because the card lists most of its trajectories as stationary.
