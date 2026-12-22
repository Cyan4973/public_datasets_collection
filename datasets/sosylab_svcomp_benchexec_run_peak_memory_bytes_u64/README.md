# SV-COMP 2021-2026 verifier runs: peak memory in bytes (uint64)

This recipe collects the peak memory of every verification run in the
International Competition on Software Verification (SV-COMP), from 2021 to
2026. BenchExec measures it with Linux cgroups on the SoSy-Lab VerifierCloud,
under a limit of 15,000,000,000 B. The values are taken from the published
`results-verified` BenchExec result XMLs and stored as raw little-endian
`uint64` byte counts.

- **Quantity**: BenchExec `memory` column, which is the peak cgroup memory of
  one verifier run (one tool on one task and property), as `<int>B`.
  - Values are multiples of 4096 (page lattice).
  - They are heavy-tailed, from 749,568 B to 15,000,203,264 B in the realized
    output; 4.3% of values are >= 14,999,000,000 B.
  - Out-of-memory runs pile up just below or at the limit (14,999,998,464 B,
    occasionally a few pages above it).
  - 12.2% of values exceed 2^32, so the width is genuinely 64-bit.
- **Sample (natural record)**: one BenchExec benchmark execution, which is one
  verifier in one competition year.
  - Each tool has exactly one result-file timestamp prefix per year (the
    build checks this). That timestamp is the single `benchexec` invocation
    that ran all of the tool's run definitions (properties) and task sets
    (categories).
  - A sample holds one value per `<run>`. Run definitions come in order of
    their first appearance in the year's index page, and task-set files
    within a run definition come in published order.
  - A probe on `cpachecker.2024-11-30_06-09-11 … SV-COMP25_unreach-call`
    showed that concatenating the 22 linked category files gives exactly the
    contents of BenchExec's own unlinked per-run-definition results file
    `…results.SV-COMP25_unreach-call.xml.bz2`. Both have 15,310 runs, with
    the same keys and identical memory values. The task-set order is the same
    except for one SoftwareSystems category.
  - Every file's `<result date>` equals its timestamp prefix, and its
    `benchmarkname` equals the tool.
- **Scope**: 2021 to 2026, all linked `results-verified` files (5,427 files,
  338,688,570 bz2 bytes). Realized output: 320 executions (samples),
  3,617,328 values, 28,938,624 bytes (2021: 30 samples, 2022: 46, 2023: 52,
  2024: 58, 2025: 62, 2026: 72). 3,618,301 runs were read, and 973 of them
  have no memory column and are skipped. No file was dropped for its
  memlimit. Medians from `filtered/<id>/ingest_stats.json`: 240 values per
  result file, 1,562 per run definition (967 run definitions) and 3,979 per
  execution. Samples range from 49 to 36,523 values, and 66 of the 320 have
  fewer than 1,000.
- **Excluded**: all demo categories. These are 2026's `*_demo` run
  definitions (C.Huawei-Concurrency-Challenges, 134 files), 2026's "SV-LIB
  Verification (Demo)" (9 files) and 2025's RuntimeException-Java (marked
  `<sup>Demo</sup>`, 3 files). Also excluded are the witness-validation track
  (`results-validated/`), Test-Comp, and every other BenchExec column
  (cputime, walltime and so on).
- **License**: CC BY 4.0. The DataCite metadata of each yearly Zenodo archive
  has rightsList `cc-by-4.0`, and the descriptions carry
  `SPDX-License-Identifier: CC-BY-4.0` and point to the web copy at
  `https://sv-comp.sosy-lab.org/<year>/results/`. The 2021 web `LICENSE.txt`
  also states it. `download.sh` re-checks all of these. Zenodo returns 403 to
  the pipeline proxy, so the files come from the publisher's web copy.

## Files

- `resources.tsv`: pinned list of result files, with year, index position,
  name, size, Last-Modified and sha256. The sha256 values come from the first fetch
  (`downloads/<id>/sha256.tsv`) and are enforced by download, build and verify.
- `scripts/discover_svcomp.py`: resolves the linked result files from a saved
  index page (`<file>.table.html` with the suffix removed) and classifies the
  demo exclusions. `download.sh` requires its kept list to equal
  `resources.tsv`.
- `download.sh`: fetches the DataCite records, the 2021 LICENSE, the six index
  pages and the result XMLs (curl `--parallel`, size-checked `.part` files).
  It validates every XML: it must decode as bz2, have a `<result>` whose name
  matches the file name, carry a memlimit, contain at least one run and not
  be truncated.
- `build.sh` → `scripts/build_svcomp.py`: ElementTree decoder, grouping,
  uint64 samples, index and `ingest_stats.json`.
- `verify.sh` → `scripts/verify_svcomp.py`: an independent re-derivation
  using the bzip2 CLI, regex parsing and `struct '<Q'`. It requires byte
  equality and checks the index, policy, floors and manifest counts.

## Missing values

- Runs without a `memory` column are skipped and counted per sample in
  `runs_without_memory`. No sentinel is written.
- A file whose `memlimit` is not `15000000000B` would be dropped and counted.
  The probes found 15 GB in every year.
- The following are fatal: non-integer values, values off the 4096 lattice,
  and more than one memory column in a run.

## Caveats

- Hardware and BenchExec versions vary across years: 8 cores in 2021-2023 and
  4 cores from 2024, on the apollon nodes, with BenchExec 3.5 to 3.32. The
  unit, the page lattice, the limit and the measurement method stay the same.
- Java verification categories are kept. They run JVM-based tools under the
  same limits.
- Executions of tools that entered few categories can be small. Examples are
  gdart-llvm (49 runs per year, 2023-2026), seal (134), brick (469) and the
  2021 Java-only tools (473). These are kept as natural records.
