# SV-COMP BenchExec per-run peak memory uint64 development

## Outcome

Accepted `sosylab_svcomp_benchexec_run_peak_memory_bytes_u64`, built from the published SV-COMP 2021-2026 `results-verified` BenchExec result XMLs of the SoSy-Lab (LMU Munich).

It is the first corpus family of per-run peak memory measurements of program executions. Existing memory-related families are either dense host gauges over time (`westermo_testsys_node_mem_available_cache_bytes_u64`) or normalized cluster fractions (`google_clusterdata2011_task_usage_f32`). Here there is one independent cgroup peak-memory value per verification run, on a 4096-byte page lattice, heavy-tailed, with a hard pile-up at the 15 GB limit.

## Source and rights

- Source: `https://sv-comp.sosy-lab.org/<year>/results/results-verified/`, the publisher's web copy of the yearly Zenodo result archives, for 2021 to 2026.
- Files: 5,427 run-set result XMLs (`*.merged.xml.bz2` for 2021-2022 plus 13 raw Java files without a merged version, `*.fixed.xml.bz2` for 2023-2026), 338,688,570 bz2 bytes. Each file is pinned in `resources.tsv` by name, index position, size, Last-Modified and sha256.
- License: CC BY 4.0. The DataCite records of Zenodo 4458215, 5831008, 7627787, 10669731, 15012085 and 18651757 each carry rightsList `cc-by-4.0`, and their descriptions carry `SPDX-License-Identifier: CC-BY-4.0` and list `results-verified/: results of verification runs` as archive content. The 2021 web `LICENSE.txt` reads "The data in this archive are licensed as CC BY 4.0." `download.sh` re-checks all of this on every run.
- Zenodo returns 403 through the pipeline proxy, so the bytes come from the SoSy-Lab web copy of the same archives.

## Shape and conversion

- Natural record: one BenchExec benchmark execution, which is one verifier in one competition year. Each tool has exactly one execution timestamp per year (the build enforces this). Every file's `<result date>` equals its timestamp prefix, and its `benchmarkname` equals the tool.
- Order inside a sample:
  - run definitions (properties), by first appearance in the year's index;
  - then task-set files, in published order;
  - then runs.
- Per run definition, this reproduces BenchExec's own per-run-definition results file (builder probe on cpachecker 2025 unreach-call: 15,310 runs, identical values).
- Value: the `<column title="memory" value="NB">` of each direct `<run>`, written unchanged as little-endian uint64, with no page division and no other columns.
- Policy:
  - values must be positive multiples of 4096, and a duplicated memory column is fatal;
  - 973 runs without a memory column are skipped and counted, with no sentinel;
  - every file has `memlimit="15000000000B"`, so none was dropped.
- Excluded: 2026 C.Huawei-Concurrency-Challenges (Demo) (134 files), 2026 SV-LIB Verification (Demo) (9 files), 2025 RuntimeException-Java demo (3 files), witness validation (`results-validated/`) and Test-Comp.

## Accepted output

- Source files: 5,427 (2021: 435, 2022: 699, 2023: 870, 2024: 1,020, 2025: 1,110, 2026: 1,293)
- Runs read: 3,618,301; runs without memory: 973
- Primary samples: 320 (2021: 30, 2022: 46, 2023: 52, 2024: 58, 2025: 62, 2026: 72)
- Primary values: 3,617,328
- Primary bytes: 28,938,624
- Sample size: minimum 49, median 3,979, maximum 36,523 values; 66 samples are under 1,000 values (natural single-category executions)
- Median per run definition: 1,562 (967 run definitions); median per result file: 240
- Value range: 749,568 to 15,000,203,264 B
- Shares: 12.18% above 2^32; 4.33% at or above 14,999,000,000 B; mode 14,999,998,464 B (3.81%)
- Distinct values: 830,330
- Strict v2: OK. Nearest family `alibaba_ebs2020_block_io_offsets_u64` at fdist 0.381 and d_bf 0.56; best_bf 4.20 (top operation `zl.divide_by_gcd`); gap_pct -9.67

## Judge checks

- `gate.py`: PASS, no warnings.
- I re-ran `verify.sh` myself: exit 0 (about 12 min). It decodes independently with the bzip2 CLI and regex, requires byte equality with every sample, and re-checks every index field, the manifest counts and the ingest stats.
- `build.sh` and the build/verify scripts have no network calls. All 5,427 sha256 pins are present and match `downloads/sha256.tsv`. No credentials appear in any script.
- Bytes (stdlib `struct` over all 320 samples):
  - all values are multiples of 4096, and the range and distribution match the claims;
  - per year, the median is 210-326 MB, p90 is 4.8-7.3 GB and the limit share is 3.1-4.7%, with the same clipping value every year, so the measurement process is consistent across 2021-2026;
  - no duplicate sample sha256;
  - among equal-length samples, at most 14.6% identical same-position values below the limit (dasa vs mlb 2026);
  - every execution timestamp falls in its competition window, so no year reuses another year's results.
- My own regex decode of 2021 cbmc (15,201 values, 9 run definitions) and 2024 swat (587 values) reproduces the stored samples exactly.
- XML structure (2021/2022 merged files, 2025 fixed file): exactly one `memory` column per run. Witness-validation merging adds no second memory column.
- Resource list: no duplicated (year, tool, rundef, taskset). The 13 raw Java files have no merged twin. The 2026 Java `valid-assert` and `no-runtime-exception` categories are ranked score rows, not demos, and are correctly kept.
- Rights: I read all six DataCite JSONs and the 2021 LICENSE.txt. They give CC BY 4.0 for the archive contents, including `results-verified/`.
- Novelty: I ran a scratch copy of `novelty.py`, patched only because the repo copy crashes with "Invalid IPv6 URL" on another recipe's URL.
  - URL and terms (sv-comp, svcomp, benchexec, sosy-lab, verifiercloud, peak memory): only this candidate matches; registry and downstream have nothing.
  - The type, instrument and archive keys return 0 matches.
  - Manifest greps for maxrss, peak memory and max_memory find nothing else.
  - Labelled `new_source`, not `new_modality`, because byte-count memory telemetry already exists in the corpus.
- Floors: the per-execution grouping is not needed to pass the median floor, since the BenchExec-native per-run-definition grouping already has a median of 1,562.
