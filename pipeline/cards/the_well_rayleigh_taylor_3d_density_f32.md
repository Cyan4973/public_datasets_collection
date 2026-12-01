# The Well (Polymathic AI) Rayleigh-Taylor Instability, TurMix3D Miscible Two-Fluid Turbulent-Mixing Simulations at Atwood 0.25: 3-D Density Cubes (128^3), Native Float32

- Candidate id: `the_well_rayleigh_taylor_3d_density_f32`
- Width: float32
- Quantity: Non-dimensional fluid density of incompressible miscible two-fluid Rayleigh-Taylor turbulence (TurMix3D DNS, log-normal random-phase initial perturbation spectra) on a 128x128x128 grid. In the At=0.25 file the density is bimodal between the pure light fluid (0.6) and the pure heavy fluid (1.0), with a continuous turbulent mixing zone in between.
- Source: https://huggingface.co/datasets/polymathic-ai/rayleigh_taylor_instability
- Resources: https://huggingface.co/datasets/polymathic-ai/rayleigh_taylor_instability/resolve/75166ae3304f95747519ce35c2e03c0c295a2691/data/train/rayleigh_taylor_instability_At_25.hdf5, https://huggingface.co/api/datasets/polymathic-ai/rayleigh_taylor_instability/tree/main/data/train, https://huggingface.co/datasets/polymathic-ai/rayleigh_taylor_instability/raw/main/README.md
- License: CC-BY-4.0
- License evidence: https://huggingface.co/datasets/polymathic-ai/rayleigh_taylor_instability/raw/main/README.md
- License quote: Dataset card YAML front matter: 'license: cc-by-4.0'. The HF API tags include 'license:cc-by-4.0'. Same The Well licensing as the accepted the_well_acoustic_scattering_maze_pressure_f32, the_well_gray_scott_reaction_diffusion_b_f32 and the_well_post_neutron_star_merger_density_f32.
- Natural record: One saved 3-D density snapshot /t0_fields/density[traj, t] of one trajectory: 128x128x128 = 2,097,152 float32 values (8,388,608 B). Suggested selection: all 9 train trajectories of the At_25 file at 4 developed-turbulence time indices (e.g. t = 30, 60, 90, 118 of 119), giving 36 cubes. Skip early, nearly two-valued frames.
- Estimated samples: 36
- Estimated primary values: 75,497,472
- Estimated download bytes: 302,300,000
- Estimated primary bytes: 301,989,888
- Decode path: Same writer layout as the three accepted Well recipes. Range-GET bytes 0-262143 and parse them with the pure-stdlib well_h5.py reader (copy from datasets/the_well_acoustic_scattering_maze_pressure_f32/scripts/). Probed: /t0_fields/density has shape (9,119,128,128,128), contiguous layout class 1, no filters, address 16,777,216, size 8,984,199,168. /dimensions/time is (119,) and /scalars/At is a scalar. Cube offset = 16777216 + (traj*119 + t)*8388608. Range-GET 8,388,608 B per cube; the bytes are already LE float32.
- Novelty kind: new_content_same_modality
- Measurement type: sim_fluid_field
- Instrument line: turmix3d_rayleigh_taylor
- Archive collection: huggingface.co/polymathic-ai
- Novelty evidence: novelty.py --terms rayleigh-taylor / 'active matter' / helmholtz: no recipe, registry, ledger or downstream hit. sim_fluid_field holds AhmedML surface pMean, PDEBench 2D compressible turbulence density, PNSM GRMHD density (log-spherical) and HyBurn f64. None is a 3-D miscible two-fluid mixing density. Byte probe of one At_25 cube (traj 2, t 80): min 0.5999995, p1 0.6000002, median 0.791, p99 1.0000005, max 1.0000015. 18.7% of voxels round to 1.00 and 13.5% to 0.60, and the pure-fluid voxels carry only last-ulp noise. Top byte lane entropy 0.0, lanes [7.59,7.31,5.98,0.0], zlib 0.706, lzma 0.596. These are not the full-mantissa smooth fields that were rejected (FIRE gas density ~ era5 humidity).
- Homogeneity: Pin a single Atwood number (At_25 file: light/heavy density 0.6/1.0). Other Atwood files put the light-fluid plateau at a different level, which is a different two-level lattice and is excluded. One solver (TurMix3D), one grid (128^3, periodic sides with slip top/bottom), one field (density), train split only.
- Risks: (1) The Well is already used by 3 accepted recipes (archive breadth). The bytes differ: 3-D bimodal plateaus. (2) The card says 60 timesteps but the file has 119 saved times. Pin from /dimensions/time. (3) Per-file 35.9 GB: fetch only the ranged cubes, with about 36 range requests of 8 MB each. (4) The nearly constant plateaus might be flagged as one-value dominance. They are not a fill value (values vary at the ulp level), and the mixing zone is about two-thirds of voxels at mid/late times. (5) Velocity is not included; it would be a separate family.
- Probe evidence: HF API 2026-11-30: rayleigh_taylor_instability sha 75166ae3304f95747519ce35c2e03c0c295a2691, license tag cc-by-4.0, not gated. 5 train files of 35,953,573,888 B (At_0625, At_125, At_25, At_50, At_75). well_h5 parse of a 256 KB head range succeeded and gave the layout above. One 8,388,608 B range GET of density[2,80] was decoded and its stats computed (see novelty_evidence).

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_214040_155098.jsonl`).
