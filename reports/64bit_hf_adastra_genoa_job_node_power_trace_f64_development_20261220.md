# Adastra GENOA job node-power float64 development

## Outcome

Accepted `hf_adastra_genoa_job_node_power_trace_f64`. Each sample is one Slurm job that ran on a single AMD EPYC GENOA node of Adastra, the French national supercomputer that CINES runs for GENCI. The sample holds the node's electrical power in watts at 20 s steps, from job start to job end. Values are copied bit for bit from the source parquet DOUBLE values.

This is the first HPC node-power family in the corpus at any width. The nearest local HPC telemetry families measure other quantities: ORFEO net byte counters (u64), ORFEO IPMI CPU temperature (u8) and NREL Eagle job wallclock (u32). Downstream, the only power-consumption family is UCI household mains power.

## Source and rights

- Dataset: Cirou (2026), *Adastra jobs MI250 mixed GENOA 90days with telemetry*, v1.0, Zenodo, doi:10.5281/zenodo.21834931.
- License: CC BY 4.0. The DataCite rightsList holds `Creative Commons Attribution 4.0 International`, SPDX `cc-by-4.0`.
- Access path: the Hugging Face mirror `Zenodo-ML/Adastra-MI250-GENOA-90days-Telemetry` at revision `0a69007017d743716080c1f890a268307b116d62`.
  - File: `AdastaJobsMix_90days.parquet`, 1,330,883,394 B.
  - LFS sha256: `a71461119f9a09e2a51dc712b251ab42ae0f71ccce92555c6733ec992a9cbf27`, checked against X-Linked-ETag.
  - Footer: 242,403 B, sha256 `4037342a…ddee`.
- Zenodo itself returns 403 through the proxy. The mirror README cites the same DOI and says "Original License: cc-by-4.0", the same pattern as the accepted ORFEO recipes.
- No user, group or node identifiers are fetched or emitted.

## Shape and conversion

- **Natural record:** one parquet row, which is one Slurm job, and its complete `node_power_consumption` list (LIST<DOUBLE>).
- **Download:** a range projection driven by the parquet footer.
  - It fetches the trailer and footer, the `partition`, `num_nodes_alloc` and `job_id` chunks of all 40 row groups (120 chunks, 334,612 B), and the power chunks of the 24 row groups that contain genoa rows (268,627,844 B).
  - Total: 269,204,867 B, about 20% of the object.
  - Every range must return HTTP 206 with the exact Content-Range.
- **Decoding:** a pure-stdlib parquet reader handles the Thrift compact footer, ZSTD via `compression.zstd`, DATA_PAGE v1 and v2, PLAIN and dictionary pages, and RLE/bit-packed repetition and definition levels. A synthetic self-test runs in every phase.
- **Selection:**
  - Rows must have `partition == 'genoa'` and `num_nodes_alloc == 1`.
  - The list must be non-null, non-empty, without null elements, at least 1000 long, finite with 0 < v < 5000 W, and not constant.
  - Failures are counted by reason. Nothing is filled.
- **Output:** each kept list is written as `<d` in source order to `job<job_id>.bin`.
- **Exclusions:** the MI250 GPU partition, multi-node jobs and the mem and cpu sibling lists stay out, which keeps one regime.

## Accepted output

- Genoa rows: 70,250. Multi-node or null-node genoa rows skipped: 16,817.
- Genoa single-node rows: 53,433. Shorter than 1000 steps: 41,868. Constant: 10.
- Primary samples: **11,555**
- Primary values: **33,918,799**
- Primary bytes: **271,350,392**
- Values per sample: minimum 1,000, median 3,244, maximum 4,324. There are natural clusters at 4,322–4,323 (24 h walltime) and 3,602–3,603 (20 h).
- Value range: 150.0219–1646.3081 W. 22 jobs exceed 1200 W at peak.
- Strict v2 (driver): **OK**.
  - Nearest family: `tr_ood:galileo_inav_delta_n_rad_per_s_f64`, fdist 0.2535, d_bf 0.51.
  - best_bf 2.385, top operation `zl.delta_int`. Production gap -5.17%.
  - No redundant series, sibling clones, fill or interleave warnings. Mode share 0.0026.

## Judge checks

- `gate.py staging/hf_adastra_genoa_job_node_power_trace_f64`: PASS, no warnings.
- `bash verify.sh` (my run): the self-test passed. Output: `verify ok samples=11555 values=33918799 bytes=271350392 median_values=3244`.
  - Verify walks the levels itself and re-applies the selection. It compares every sample byte for byte and every index field, rejects extra files, and checks the manifest totals.
  - build and verify make no network calls.
- Bytes (8 random samples, inspected with `struct`):
  - float32-exact 0.05–0.3%, integers 0%, distinct share 70–83%, and about 17% exact repeats of the previous step from the publisher's resampling.
  - Per-job means range from 378 to 726 W.
  - No duplicate sha256 and no duplicate 128-byte prefixes.
- Independent decoder cross-check: HF datasets-server rows (pyarrow) for global rows 0, 30742, 31305 and 70030 equal the sample files exactly. Rows 1 and 2 are multi-node jobs (6 and 8 nodes) and are correctly absent.
  - The footer statistics' min/max for row groups 0 and 12 equal the selected samples' extrema.
  - The 3,783 footer nulls in row group 0 are all inside one multi-node job's list, which is excluded.
- Rights: I fetched the DataCite record myself and confirmed CC BY 4.0 for this DOI. The pinned mirror README cites the same DOI and license. The X-Linked-Size and X-Linked-ETag pins match live headers. No credentials appear in any script.
- Novelty:
  - novelty.py term, type, instrument and archive checks: no matches. `--url` crashes on another recipe's malformed URL (a tool bug), so I grepped datasets/, attempts/ and reports/ by hand: no Adastra or 21834931.
  - The downstream registry and `transformer/source_data` have no HPC power family.
- Threshold: the 1000-step threshold filters natural records rather than concatenating them. It has precedent in accepted recipes (digitraffic runs with at least 1000 fixes, PacBio ZMWs with NumEvent at least 1000, Pfam profiles of at least 50 positions).
- Minor documentation nit: the manifest's `semantic_meaning` says "about 150-1430 W", a number from the probe. The realized maximum, 1646 W, is recorded in the README and in the verify output.
