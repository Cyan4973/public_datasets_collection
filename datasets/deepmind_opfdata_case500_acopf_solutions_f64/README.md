# DeepMind OPFData (GridOpt) case500_goc AC-OPF solutions, float64

This recipe collects AC optimal-power-flow (AC-OPF) solutions from DeepMind's
OPFData/GridOpt release 1. Each instance is the PGLib grid
`pglib_opf_case500_goc` with randomly perturbed loads. The publisher solved
every instance with PowerModels.jl (ACPPowerModel) and the IPOPT
interior-point solver. Only the solver's optimal state is emitted, as native
IEEE float64. Two primary series give one sample per solved instance:

| series | source field | values per instance |
|---|---|---|
| `bus_voltage_angle_magnitude_f64` | `solution.nodes.bus`, `[va (rad), vm (p.u.)]` interleaved per bus, 500 buses | 1,000 |
| `branch_power_flow_f64` | `solution.edges.ac_line.features` (536 rows), then `solution.edges.transformer.features` (192 rows), `[pf, qf, pt, qt]` in p.u. | 2,912 |

The recipe does not emit grid input features (loads, generator limits and
costs, impedances, voltage bounds) or the generator solution `[pg, qg]` (171
x 2).

> **Disclaimer (from the publisher's LICENSE):** GridOpt is a synthetic
> dataset. It is not intended for, and has not been validated for,
> real-world use. No reliance should be placed on its precision or accuracy
> as a proxy for real-world data, or on its applicability to real-world
> optimal power flow problems.

## Source and license

- Bucket: `gs://gridopt-dataset` (public, anonymous), README at
  <https://storage.googleapis.com/gridopt-dataset/README>, technical report
  arXiv:2406.07234.
- Object: `dataset_release_1/pglib_opf_case500_goc_0.tar.gz`, GCS generation
  `1713959852406713`, 1,203,343,027 bytes, md5Hash `BHReYVYuVEOcCW7DxSPpEA==`.
  The shard holds about 15,000 instances (`group_0/example_<N>.json`, about
  790 KB of JSON each, about 80 KB compressed).
- License: CC BY 4.0. The LICENSE object reads "Copyright 2024 DeepMind
  Technologies Limited. Grid Opt License. Licensed under the Creative Commons
  Attribution 4.0 International License (CC BY 4.0)". `download.sh` saves
  this text and fails if the grant disappears.

## Bounded subset

The recipe downloads only bytes `0..334,999,999` of the shard: a fixed
335,000,000-byte prefix, fetched with `x-goog-if-generation-match` so the
object cannot be silently replaced. The prefix is a truncated gzip stream by
design, so do not test it with `gzip -t`. `download.sh` checks:

- the generation and total object size, from response headers;
- the exact prefix length;
- the gzip magic bytes;
- a semantic parse of the first tar member and the first example JSON.

`build.sh` inflates the prefix incrementally with `zlib.decompressobj(31)`
and walks the ustar headers, handling pax `x`/`g` and GNU `L`/`K` headers.
It drops the final member, which the prefix cuts off, and emits the first
**3,900** usable instances. The prefix holds exactly **4,175** complete
members (the cut tail member is `group_0/example_13755.json`), a margin of
7% over 3,900. Both values are pinned from the first download (2026-11-30)
in `scripts/opfdata.py` (`EXPECTED_COMPLETE_EXAMPLES = 4175`,
`PREFIX_SHA256 = ed294fcaa7a3233a7d8867b8ade0b9ca900bec0d8b65d4c68297ca0cea5e4cc8`)
and in `download.sh` (the SHA-256), and are also written to
`filtered/<id>/ingest_stats.json`.

**Member order.** The recipe keeps the archive's own member order, which is
lexical by file name (`example_0`, `example_1`, `example_10`, `example_100`,
`example_1000`, `example_10000`, `example_10001`, ...), not numeric. The
3,900 instances are therefore a deterministic but non-contiguous subset of
example IDs. Instances are independent load draws, so order carries no
temporal meaning. Each sample is named `<seq:04d>_example_<N>.bin`. Its index
row records `tar_position`, `example_id`, `source_member`, the solver
`objective`, and the worst vm-bound violation.

## Solver status and skip policy

Release 1 publishes only solved instances. `metadata` contains only
`objective`; there is no convergence or termination flag to report. The
index therefore records `solver_status = "solved_published_no_status_flag"`
and the objective for every instance. Build and verify apply the same skip
policy. An instance is skipped when:

- the objective is missing, non-finite, or <= 0;
- any emitted solution value is non-finite or non-numeric;
- any bus vm lies outside its own grid `[vmin, vmax]` by more than 1e-4 p.u.

More than 1% skipped instances is fatal. Every decision is listed in
`filtered/<id>/example_status.tsv`. In the 49-instance probe, no instance was
skipped, and the worst bound overshoot was about 1.1e-8 (IPOPT's interior
tolerance).

The following are fatal, not skips:

- invalid JSON in a complete member;
- wrong row counts;
- a grid topology change (ac_line/transformer senders and receivers must be
  identical in every instance).

## Homogeneity and diversity

The material is one grid, one release (load perturbation only; the N-1
topology release is excluded), one solver, and a fixed record length. The
two series are kept separate so that each one is a single regime:

- bus: radians and p.u. interleaved, as stored;
- branch: p.u. power flows.

Build and verify both reject near-duplicate consecutive instances:

- per pair: branch median relative difference >= 0.02, va median relative
  difference >= 0.002, and at most 10% bit-identical values;
- across all pairs: median branch relative difference >= 0.05.

In the realized build (3,900 instances, 3,899 consecutive pairs; the
49-instance probe gave similar values):

- branch relative difference: median 0.064, minimum 0.045 (the per-pair
  floor is 0.02; the 0.05 floor applies to the median only);
- va relative difference: median 0.039, minimum 0.008;
- identical values: at most 1.9%, which are exact zeros;
- objectives ranged from 429.2k to 481.1k, all 3,900 distinct;
- largest vm bound excursion 1.1e-8 p.u.; no instance was skipped.

vm by itself varies little between instances (median relative difference
about 0.001): voltage magnitudes sit near 1 p.u., often at their bounds.
About 2% of the values round-trip exactly through float32, so the data uses
the full float64 width.

## Conversion

`json.loads` reads the shortest round-trip repr of each IPOPT double, which
gives back the exact source float64. `NaN`/`Infinity` tokens are mapped to
NaN and then rejected by the skip policy. Values are written with `struct`
`'<d'` in row-major order. `verify.sh` re-derives every sample through a
separate code path (stdlib `tarfile` in `r|gz` stream mode) and then checks:

- the sample bytes, sha256, and min/max against the index;
- the provenance fields;
- that there are no duplicate or stray files;
- that no sample is degenerate (fewer than 1/4 distinct values);
- the near-duplicate thresholds;
- the manifest totals.

## Realized output

- 7,800 primary samples (3,900 per series);
- 15,256,800 float64 values;
- 122,054,400 bytes (31,200,000 bus + 90,854,400 branch);
- 1,000 values per bus sample and 2,912 per branch sample (pooled median 1,956,
  as reported by the gate);
- 4,175 complete members in the prefix, 3,900 used, none skipped.

## Run

```bash
bash staging/deepmind_opfdata_case500_acopf_solutions_f64/download.sh   # ~335 MB
bash staging/deepmind_opfdata_case500_acopf_solutions_f64/build.sh
bash staging/deepmind_opfdata_case500_acopf_solutions_f64/verify.sh
```

Logs are written to `.data/logs/deepmind_opfdata_case500_acopf_solutions_f64/`.

## Novelty

The nearest local family is `pglib_opf_matpower_cases_numeric`. It holds the
static MATPOWER case parameters of the same base grids, at low decimal
precision. This recipe instead holds the solver's optimal state (angles,
voltages, flows) under thousands of perturbed loads, a new quantity.
`novelty.py` finds no recipe, registry, or downstream matches for
gridopt/opfdata.
