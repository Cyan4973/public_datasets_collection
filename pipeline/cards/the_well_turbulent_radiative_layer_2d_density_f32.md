# The Well (Polymathic AI, CC BY 4.0) Turbulent Radiative Mixing Layer 2-D (Athena++, 9 Cooling Times t_cool = 0.03-3.16): Gas Density of a Hot/Cold Radiatively Cooling Shear Layer per Saved Time Step (128x384), Native Float32

- Candidate id: `the_well_turbulent_radiative_layer_2d_density_f32`
- Width: float32
- Quantity: Gas mass density (code units) of a 2-D Kelvin-Helmholtz mixing layer between hot dilute gas (rho about 1) and cold dense gas (rho about 100) with radiative cooling: two turbulent phases with a 100x density contrast and a cooling-controlled intermediate-density mixing population. One series: /t0_fields/density only. Pressure and velocity are excluded.
- Source: https://huggingface.co/datasets/polymathic-ai/turbulent_radiative_layer_2D
- Resources: https://huggingface.co/api/datasets/polymathic-ai/turbulent_radiative_layer_2D, https://huggingface.co/datasets/polymathic-ai/turbulent_radiative_layer_2D/resolve/2ee7756575ff6f90981d0308cbcb6a2ab5995bdc/data/train/turbulent_radiative_layer_tcool_0.03.hdf5, https://huggingface.co/datasets/polymathic-ai/turbulent_radiative_layer_2D/resolve/2ee7756575ff6f90981d0308cbcb6a2ab5995bdc/data/train/turbulent_radiative_layer_tcool_3.16.hdf5, https://huggingface.co/datasets/polymathic-ai/turbulent_radiative_layer_2D/resolve/2ee7756575ff6f90981d0308cbcb6a2ab5995bdc/README.md
- License: CC-BY-4.0
- License evidence: https://huggingface.co/datasets/polymathic-ai/turbulent_radiative_layer_2D/resolve/main/README.md
- License quote: license: cc-by-4.0 (YAML front matter of the dataset card; HF API cardData.license = 'cc-by-4.0')
- Natural record: One saved time step of one trajectory: density[traj, t, :, :], 128x384 = 49,152 float32 values (192 KB). There are 9 train files (one per t_cool: 0.03, 0.06, 0.10, 0.18, 0.32, 0.56, 1.00, 1.78, 3.16), each shaped (8, 101, 128, 384), for 72 trajectories x 101 steps.
- Estimated samples: 720
- Estimated primary values: 35,389,440
- Estimated download bytes: 141,600,000
- Estimated primary bytes: 141,557,760
- Decode path: Same as the accepted Well recipes. Parse a 256 KB head range with well_h5.py. Probes found /t0_fields/density contiguous, unfiltered '<f4' at address 16777216, shape (8,101,128,384), size 158,859,264, in the tcool_0.03 file (the other files have identical sizes, 654,311,424 bytes). Fetch each frame with one exact range GET at 16777216 + ((traj*101 + t)*49152)*4 and write the bytes unchanged. Suggested plan: 10 staggered steps per trajectory (skip t=0), plus the accepted Well near-duplicate frame rule.
- Novelty kind: new_content_same_modality
- Measurement type: sim_fluid_field
- Instrument line: athena_pp_radiative_mixing_layer
- Archive collection: huggingface.co/polymathic-ai
- Novelty evidence: No Well turbulent_radiative_layer dataset appears in the registry, ledger, recipes or downstream (grep on attempts/dataset_status.tsv and pipeline/candidates.tsv, plus novelty --list-width 32). Its measurement type, sim_fluid_field, already has 5 members, so this is new content in a known modality. The byte regime is a bimodal two-phase density: percentiles of log10 rho put about half the cells at -0.13..-0.04 (0.74-0.91) and the rest at 1.9..2.02 (80-105). Range-read frames gave xz 1.58 (t_cool 0.03 traj 2 t 60), 1.68 (t_cool 3.16 traj 4 t 90) and 1.88 (t_cool 3.16 traj 1 t 5). Each plateau carries real turbulent variation (about 40k distinct values per 49k-value frame), not ulp noise.
- Homogeneity: One code (Athena++ setup in The Well), one quantity and unit, one grid (128x384), with fixed hot/cold density contrast. The only varied parameter is the cooling time t_cool, the dataset's designed sweep (stored as /scalars/tcool). All 9 train files share the same layout and byte size.
- Risks: Highest Strict v2 risk of the three: the accepted the_well_rayleigh_taylor_3d_density_f32 is also a two-plateau density family ('pure-fluid plateaus at 0.6 and 1.0' plus a mixing zone). The plateau ratio (100x vs 1.67x) and noise level differ, but scale-invariant features may still land within fdist 0.15. Each sample is small (49k values), which is fine for the floor. Revision must be pinned to sha 2ee7756575ff6f90981d0308cbcb6a2ab5995bdc. Rank this below the other two candidates.
- Probe evidence: HF API: polymathic-ai/turbulent_radiative_layer_2D, gated False, sha 2ee7756575ff6f90981d0308cbcb6a2ab5995bdc, license cc-by-4.0, 9 train files of 654,311,424 bytes (5.9 GB). A 256 KB head range of tcool_0.03 parsed with well_h5.py: /t0_fields/density and /t0_fields/pressure (8,101,128,384) '<f4' contiguous unfiltered at 16777216 and 176160768, /t1_fields/velocity (8,101,128,384,2) at 335544320, /scalars/tcool. 192 KB frame range GETs returned HTTP 206 with the stats quoted above (density min 0.733-0.994, max 97.7-104.8).

Proposed by the autocollect scout on 2026-12-19 (transcript `.data/pipeline/logs/scout_32bit/scout.20261219_174528_744068.jsonl`).
