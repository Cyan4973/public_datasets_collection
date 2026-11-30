# DeepMind OPFData case500_goc AC-OPF solutions float64 development

## Outcome

Accepted `deepmind_opfdata_case500_acopf_solutions_f64`, built from DeepMind's OPFData/GridOpt release 1 (load perturbations only).

This family is distinct from the accepted `pglib_opf_matpower_cases_numeric` recipe:

- The earlier recipe keeps the static MATPOWER case parameters of the PGLib benchmark grids: bus, branch, generator and cost rows at low decimal precision.
- This recipe keeps the IPOPT optimal state of one grid, `pglib_opf_case500_goc`, solved under thousands of randomly perturbed loads: voltage angles and magnitudes, and branch power flows.

## Source and rights

- Source: public GCS bucket `gridopt-dataset`, object `dataset_release_1/pglib_opf_case500_goc_0.tar.gz`.
  - GCS generation `1713959852406713`.
  - Full object 1,203,343,027 bytes, md5Hash `BHReYVYuVEOcCW7DxSPpEA==`.
- Fetched subset: bytes 0..334,999,999 only, requested with `x-goog-if-generation-match`.
  - Prefix SHA-256: `ed294fcaa7a3233a7d8867b8ade0b9ca900bec0d8b65d4c68297ca0cea5e4cc8`.
- Generator: PowerModels.jl `ACPPowerModel` with the IPOPT interior-point solver (technical report arXiv:2406.07234).
- License: CC BY 4.0.
  - The bucket LICENSE object (895 bytes, SHA-256 `9d4fe4d061562f10c59d718d44ed263164db8e180f4ab8208d77d80e06562fa3`) reads "Copyright 2024 DeepMind Technologies Limited. Grid Opt License. Licensed under the Creative Commons Attribution 4.0 International License (CC BY 4.0)".
  - The grant covers the GridOpt dataset as a whole, which is the bucket content.
  - The publisher's synthetic-use disclaimer is preserved in the README.
  - `download.sh` saves the LICENSE text and fails if the CC BY 4.0 grant disappears.

## Shape and conversion

Each natural record is one solved OPF instance (`group_0/example_<N>.json`, about 790 KB of JSON). It yields one sample per series:

| series | source field | values per sample |
|---|---|---|
| `bus_voltage_angle_magnitude_f64` | `solution.nodes.bus`: [va (rad), vm (p.u.)] per bus, 500 buses | 1,000 |
| `branch_power_flow_f64` | `solution.edges.ac_line.features` (536 rows) then `solution.edges.transformer.features` (192 rows): [pf, qf, pt, qt] in p.u. | 2,912 |

How the build works:

- It inflates the truncated gzip prefix as a stream and walks the ustar headers (pax and GNU long-name aware).
- It drops the cut tail member `example_13755.json`.
- It takes the first 3,900 complete members in archive order. That order is lexical by file name, which is documented, and every index row records the tar position and example ID.
- Values come from `json.loads`. The source tokens are shortest-repr doubles, so they round-trip exactly. Each value is written with `struct '<d'`.
- Grid input features and generator [pg, qg] are not emitted.

Skip policy, identical in build and verify:

- The release has no solver status flag, so each index row records `solver_status = "solved_published_no_status_flag"` and the objective.
- An instance is skipped if its objective is missing or ≤ 0, if any emitted value is non-finite, or if any vm lies outside its bounds by more than 1e-4.
- More than 1% skipped is fatal. Realized: 0 skipped, worst vm bound excursion 1.1e-8.

## Accepted output

- Complete members in the prefix: 4,175 (pinned); used: 3,900; skipped: 0.
- Primary samples: 7,800 (3,900 per series).
- Primary values: 15,256,800.
- Primary bytes: 122,054,400 (bus 31,200,000; branch 90,854,400).
- Sample sizes: 1,000 values (bus) and 2,912 values (branch); pooled median 1,956.
- Consecutive-instance diversity:
  - branch median relative difference: median 0.064, min 0.045;
  - va: median 0.039, min 0.008;
  - maximum identical-value fraction 0.019 (exact zeros only).
- Objectives: 429.2k to 481.1k, all 3,900 distinct.
- Aggregate SHA-256 of the sample SHA-256s: `5fcfd94a2b570cc206685deba9ecab37c5b1529283bc52ebcaf3103f21d21742`.
- Measured breadth: OK.
  - bus: nearest `megascenes_colmap_sfm_point_xyz_f64`, distance 0.092;
  - branch: nearest `robomimic_v15_mujoco_sim_states_f64`, distance 0.053.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/deepmind_opfdata_case500_acopf_solutions_f64` passes with no warnings.
- **verify.sh:** I ran it myself and it passed in 33 s. It re-derives all 3,900 instances through stdlib `tarfile` (a code path separate from the build walker) and checks bytes, SHA-256, min/max, provenance, stray files, the near-duplicate floors and the manifest totals.
- **Local-only build:** `build.sh` and `verify.sh` read only the local prefix file. Nothing in the recipe holds credentials.
- **Source spot check:** I parsed `example_0.json` from the prefix with my own zlib/tar reader.
  - Bus and branch samples 0000 equal the parsed JSON lists exactly.
  - All 4,255 solution tokens are 16-17-digit shortest-repr doubles that round-trip, so float64 is the native width. Bus is 0% exact in float32, branch 2.7%.
- **Value ranges** (5 samples per series, then 300 random samples):
  - va: −0.67 to 0.07 rad; vm: 0.975 to 1.100 p.u.; branch flows: −11.64 to 11.65 p.u.; losses pf+pt ≥ −4e-16. All physically plausible.
  - About 6% of branch positions are fixed across instances: 64 always zero and 110 essentially constant, which looks like branches at their limits. This is why the branch min/max are identical across samples.
  - vm varies only about 1% across instances. These are weaker but legitimate parts of the material, and no fill value dominates.
- **Near-duplicates:** random non-consecutive pairs have the same spread as consecutive ones (branch min 0.046, median 0.063). The TSIS screen-out case (1.9e-4 change at about 9 significant digits) does not apply.
- **License:** I fetched the live LICENSE and README. The LICENSE SHA-256 matches the pinned value.
- **Novelty:**
  - `novelty.py --url`/`--terms`: no registry or other-recipe matches for gridopt, opfdata or acopf. The `pglib` matches are the static case-matrix families, locally and downstream.
  - `--type power_flow_solution`, `--instrument` and `--archive`: 0 matches each.
  - Labelled `new_quantity`: the power-grid case domain exists, but solver solution state does not.
