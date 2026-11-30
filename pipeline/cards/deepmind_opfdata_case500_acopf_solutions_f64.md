# DeepMind OPFData/GridOpt (CC BY 4.0): Solved AC Optimal-Power-Flow Instances for PGLib case500_goc under Load Perturbation (PowerModels.jl + IPOPT): Per-Instance Bus Voltage and Branch Power-Flow Solution Vectors, Native Float64

- Candidate id: `deepmind_opfdata_case500_acopf_solutions_f64`
- Width: float64
- Quantity: Interior-point (IPOPT) AC-OPF optimal solutions per perturbed-load instance. Bus voltage solution: angle va (rad) and magnitude vm (p.u.), 500 x 2 = 1000 values. Branch flow solution: ac_line and transformer [pf, qf, pt, qt] in p.u., (536 + 192) x 4 = 2912 values. Generator [pg, qg] (342 values) can be an auxiliary series.
- Source: https://storage.googleapis.com/gridopt-dataset/README
- Resources: https://storage.googleapis.com/storage/v1/b/gridopt-dataset/o?prefix=dataset_release_1/pglib_opf_case500_goc, https://storage.googleapis.com/gridopt-dataset/dataset_release_1/pglib_opf_case500_goc_0.tar.gz, https://storage.googleapis.com/gridopt-dataset/LICENSE, https://arxiv.org/abs/2406.07234
- License: CC BY 4.0
- License evidence: https://storage.googleapis.com/gridopt-dataset/LICENSE
- License quote: Copyright 2024 DeepMind Technologies Limited. Grid Opt License. Licensed under the Creative Commons Attribution 4.0 International License (CC BY 4.0)
- Natural record: One solved OPF instance (example_N.json inside the shard tar.gz): its solution vectors. Bus series has 1000 values per instance and branch series 2912 per instance, both above the 1000 median floor.
- Estimated samples: 3,900
- Estimated primary values: 15,256,800
- Estimated download bytes: 320,000,000
- Estimated primary bytes: 122,054,400
- Decode path: curl a bounded byte-range prefix (about 320 MB) of dataset_release_1/pglib_opf_case500_goc_0.tar.gz, following the BAM-prefix precedent. In Python, inflate with zlib.decompressobj(31) as a stream, walk ustar 512-byte headers, json.loads each complete example_*.json and drop the truncated tail member. Take solution.nodes.bus (va,vm), solution.edges.ac_line.features and solution.edges.transformer.features (pf,qf,pt,qt), and pack with struct '<d'. JSON floats are Python repr of IPOPT doubles, so they round-trip exactly to f64. Stdlib only.
- Novelty kind: new_quantity
- Measurement type: power_flow_solution
- Instrument line: PowerModels.jl AC-OPF with IPOPT interior-point solver (DeepMind GridOpt generator)
- Archive collection: gcs_deepmind_gridopt
- Novelty evidence: novelty.py --url on the bucket and --terms gridopt, opfdata, 'optimal power flow': no recipe, registry, ledger or downstream matches (same-host-only hits are unrelated storage.googleapis.com recipes). --type power_flow_solution --archive gcs_deepmind_gridopt: 0 and 0. The nearest local family is pglib_opf_matpower_cases_numeric (power_grid_case_data): static MATPOWER case parameters at low decimal precision, the same base grids but a different quantity. This candidate is the solver's optimal state (angles, voltages, flows) under thousands of perturbed loads. No grid input features are emitted.
- Homogeneity: One grid (pglib case500_goc), one release (dataset_release_1, load perturbation only; the N-1 topology release is excluded), one solver (PowerModels.jl ACPPowerModel + IPOPT), fixed record length. Bus angle/voltage and branch flows are separate primary series, so each series has one unit family (rad and p.u. interleaved per bus as stored; p.u. power for flows). Instances differ substantively: on case118, median relative branch-flow difference between consecutive examples was 0.196 and objectives ranged 92.4k-99.7k, so these are not near-duplicates (unlike the TSIS screen-out).
- Risks: (1) Full-mantissa solver f64 could be zlsim-close to another f64 family. Distinct features include vm pinned at bounds (e.g. 1.0600000094), sign-antisymmetric pf/pt pairs and exact zeros. (2) Synthetic/solver material: the README disclaims real-world validity, but this is a published stable artifact, not a local numericization. (3) A bounded prefix of a 1.2 GB shard: it must stop at a member boundary and pin the byte length and expected example count. (4) Example order inside the tar is lexical (example_0, example_1, example_10, ...). That is fine, but it should be documented.
- Probe evidence: GCS JSON API listing: 10 grids x 20 shards each, case500_goc about 1203 MB per shard (15k examples). The LICENSE and README objects were fetched and quoted. A 3 MB range GET of pglib_opf_case500_goc_0.tar.gz inflated to 37 complete examples of about 790 KB JSON each (about 81 KB compressed each). Solution counts per example: bus 1000, generator 342, ac_line 2144, transformer 768 (4254 total), f32-exact fraction 0.019, 70 zeros. A case118 probe confirmed JSON keys grid/solution/metadata and values like va=-0.46481882966300714, vm=1.02122750765366.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_64bit/scout.20261130_144434_044325.jsonl`).
