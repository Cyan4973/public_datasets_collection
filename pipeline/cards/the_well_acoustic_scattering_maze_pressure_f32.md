# The Well (Polymathic AI) Acoustic Scattering - Maze: Clawpack Variable-Coefficient Linear-Acoustics Simulations, Pressure Field Snapshots (256x256, rho walls 1e6 vs paths 3), Native Float32

- Candidate id: `the_well_acoustic_scattering_maze_pressure_f32`
- Width: float32
- Quantity: Acoustic pressure p(x,y,t) from 2-D variable-coefficient linear acoustic equations (Clawpack finite-volume, K=4). The waves come from 1-6 high-pressure rings in maze paths, with near-total reflection at density walls. The fields have sharp wavefronts, interference and discontinuities at walls.
- Source: https://huggingface.co/datasets/polymathic-ai/acoustic_scattering_maze
- Resources: https://huggingface.co/datasets/polymathic-ai/acoustic_scattering_maze/resolve/main/data/train/acoustic_scattering_maze_chunk_0.hdf5, https://huggingface.co/api/datasets/polymathic-ai/acoustic_scattering_maze
- License: CC BY 4.0
- License evidence: https://huggingface.co/datasets/polymathic-ai/acoustic_scattering_maze
- License quote: license: cc-by-4.0 (dataset card YAML front matter; 'This Dataset is part of The Well Collection')
- Natural record: One saved time step of one simulation's pressure field: /t0_fields/pressure[traj, step] = 256x256 = 65,536 float32 values (262,144 bytes).
- Estimated samples: 500
- Estimated primary values: 32,768,000
- Estimated download bytes: 132,000,000
- Estimated primary bytes: 131,072,000
- Decode path: Reuse the accepted the_well_gray_scott_reaction_diffusion_b_f32 range-fetch pattern. Range-GET the HDF5 superblock and header (the first 1 MB is enough). Locate the contiguous layout message of t0_fields/pressure; the probe found one at header byte 13824: addr 50,331,648, size 5,295,308,800 = 20,200 frames = 100 trajectories x 202 steps. Range-GET selected frames at addr + (traj*202 + step)*262144, e.g. 10 steps from 20..200 for ~50 trajectories across 3-5 chunk files. Decode little-endian float32 with struct/array. No filters, since the layout is contiguous.
- Novelty kind: new_quantity
- Measurement type: sim_acoustic_wavefield
- Instrument line: clawpack_pyclaw_acoustics_2d
- Archive collection: huggingface.co/polymathic-ai
- Novelty evidence: novelty.py --type sim_acoustic_wavefield: 0 families. No acoustic_scattering terms in datasets, registry or ledger. The archive overlap is only The Well itself (accepted: post-neutron-star-merger GRMHD density, Gray-Scott reaction-diffusion), which are different PDE classes. Wave-equation pressure fields with reflecting walls are absent from sim_fluid_field (CFD/GRMHD/PDEBench density) and sim_solid_field.
- Homogeneity: One simulator (Clawpack, double precision, stored float32), one PDE, fixed K=4, rho in {3, 1e6}, one grid (256x256 uniform), one field (pressure), one dataset variant (maze). Do not mix it with the inclusions or discontinuous variants. Skip step 0 (the flat field with rings).
- Risks: Smooth float32 simulation fields have hit WEAK verdicts before (CryoET tomogram and FIRE gas density matched wmap/era5). Wave-interference patterns with hard wall discontinuities and large empty-wall regions may be distinct, but that is uncertain. Late steps may be lower-amplitude and diffuse. Files are 16 GB, so range fetches through the HF Xet CDN redirect are required; the 1 MB head range worked here.
- Probe evidence: HF API: polymathic-ai/acoustic_scattering_maze, license cc-by-4.0, 31 siblings (train/test chunk_*.hdf5, ~16.0 GB each; x-linked-size 15,980,298,240 for chunk_0). A range GET of bytes 0-1048575 via resolve/main with -L returned a valid HDF5 signature. Names present: t0_fields, t1_fields, pressure, velocity, density, speed_of_sound, n_trajectories, time. Contiguous layout v3 messages found: 100-frame constant fields (26,214,400 B), pressure 20,200 frames, velocity 40,400 frames. README: 2000 trajectories, 201 steps of 256x256, Clawpack, rho walls 1e6 and paths 3.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_130606_291753.jsonl`).
