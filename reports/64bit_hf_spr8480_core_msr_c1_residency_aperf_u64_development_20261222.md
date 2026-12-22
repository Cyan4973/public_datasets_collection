# Sapphire Rapids per-core MSR counters (C1 residency, APERF) uint64: development report

## Outcome

Accepted `hf_spr8480_core_msr_c1_residency_aperf_u64`. It holds two primary native uint64 series of raw free-running per-core hardware counters from a dual-socket Intel Xeon Platinum 8480+ server with 112 cores:

- `core_c1_residency_u64`: MSR_CORE_C1_RES, which advances at the TSC rate while the core idles in C1.
- `core_aperf_u64`: IA32_APERF, which counts actual core cycles in C0.

There is one sample per 0.5 s-cadence measurement round, with all cores in channel-major order. No CPU-register counter family existed in the local corpus, the registry or the downstream corpus. The closest comparable modality is cumulative HPC telemetry counters (ORFEO interface bytes, LLNL IB counters, Backblaze SMART), so the novelty kind is `new_source`, not `new_modality`. Strict v2 rates both series STRONG.

## Source and rights

- Original deposit: Madella, Del Vecchio, Diversi, Bartolini (University of Bologna), *Dataset for Compact Thermal and Power Models for Manycore Multichiplet Architectures: A Case Study on Intel Sapphire Rapids Processor*, Zenodo v1.0.0, doi:10.5281/zenodo.24162262. The related paper is CF '26, doi:10.1145/3801487.3801828.
- License: CC BY 4.0. The DataCite `rightsList` has `rightsIdentifier` cc-by-4.0 with the legalcode URI, and download.sh re-checks it. The mirror README body says "Original License: cc-by-4.0". Its YAML `license: other` tag is the same mirror placeholder that was accepted for `hf_adastra_genoa_job_node_power_trace_f64` and `hf_qualikiz_imas_jet_linear_growth_rate_f64`.
- Access: zenodo.org returns HTTP 403 to this network, so the files come from the Zenodo-ML Hugging Face byte mirror at revision `6e9c26532109ceb028289a80291133fb43e7938b`.
  - `waves_core.parquet`: 380,008,635 B, SHA-256 `10c2d381…0a432`, 10,424,064 rows, 30 row groups.
  - `idle_core.parquet`: 1,018,492 B, SHA-256 `95834971…010b5`, 33,600 rows, 3 row groups.
  - The README is hash-pinned.
  - Total download is 381,046,787 B. `prbs_core.parquet` (4.94 GB) is never fetched.

## Shape and conversion

- **Reader.** A pure-stdlib Parquet reader decodes the Thrift compact footer, ZSTD pages (Python 3.14 `compression.zstd`), PLAIN/dictionary/DELTA_BINARY_PACKED/BYTE_STREAM_SPLIT encodings, v1/v2 pages and optional columns. It is copied from and extends the accepted ORFEO reader.
- **Checks.** Per row group, the decoded min/max/null counts of round_id, t, core, C1 and aperf must equal the writer's footer statistics. The sort order (round, core run, strictly increasing t) is checked, and any violation is fatal. A counter decrease within a core run is also fatal.
- **Natural record.** One measurement round: the source's documented unit, one row per round in rounds.csv. All 112 cores are recorded simultaneously and emitted channel-major, as in the accepted EEG-session and MAST-shot multichannel recipes. A single core run (160-240 reads) is a channel of the round, not an independent record. `core_run_lengths` in the index allows per-core splitting.
- **Selection.** Only rounds with a median within-core interval of 0.5 s ± 0.01 s are kept. The per-read increment scales with the interval, so other cadences would mix scales. 70 rounds at 0.3 s and 15 at 5 s are excluded. No round failed the ≥1,000-value, ≥10% change-fraction or non-constant rules.
- **Missing values.** Null counter reads are dropped and counted per sample. No sentinel is written.

## Accepted output

| series | samples | values | bytes | value range | bits | nulls dropped | aggregate SHA-256 (path-sorted concat) |
|---|---|---|---|---|---|---|---|
| core_c1_residency_u64 | 291 | 5,222,799 | 41,782,392 | 40,443,985,804,880 – 196,453,699,477,520 | 48 | 881 | `89028d8fa6b51a1814cf8686c9ef31bd24836633b23521a620d79beb8f2caf58` |
| core_aperf_u64 | 291 | 5,222,796 | 41,782,368 | 486,399,147,518 – 61,669,749,318,964 | 46 | 884 | `0f3403478c01461b106fa4f42e5869dbcda1063bc30728d81bb6e92606161ca0` |

- Total: 582 samples, 10,445,595 values, 83,564,760 B.
- Samples hold 17,849 to 26,880 values, median 17,920.
- Rounds kept: 290 waves rounds (2012–2301, 112 × 160 reads, 79.5 s each with 15.5 s gaps) and idle round 3832 (112 × 240).
- Strict v2: STRONG for both series.
  - C1: best_bf 3.77 (tokenize_numeric). Nearest is openbluebrain spike times, fdist 0.54.
  - aperf: best_bf 2.90 (delta_int). Nearest is hf_olmo phase_start_mono_ns, fdist 0.404, d_bf 0.136.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Caveats

- **Narrow workload.** 290 of 291 rounds come from one 7.6 h campaign on one machine. Content still varies by round: 282 distinct active-core sets, 0–26 active cores, median busy-step fraction 3.9%.
- **Cumulative counters.** Both series are cumulative, but they are the native register reads. The deltas carry real entropy: idle-residency jitter, frequency and busy/idle switching. This matches the accepted ORFEO and Backblaze counter precedents.
- **Absolute offsets.** Values carry uptime offsets, so they jump at core boundaries inside a sample. This is documented.
- **Possible follow-up.** A range-fetched subset of prbs_core could add workload diversity in a future recipe.

## Judge checks

- **Gate.** `gate.py` passes with no warnings. I ran `verify.sh` myself and it passed: pinned SHA-256s, self-test, and an independent whole-column re-derivation of all 582 samples, index fields and manifest counts.
- **Bytes.** I inspected 7 samples per series with `struct '<Q'`. All values and steps are physically consistent:
  - C1 steps are about 9.86e8 per 0.5 s, i.e. a 2.0 GHz TSC with cores about 98.6% in C1.
  - APERF steps are about 1.5e7 when idle and up to about 1.5e9 when busy.
  - C1 values are all multiples of 80, which is genuine hardware structure: a 25 MHz crystal × 80 = 2.0 GHz TSC.
- **Independent decode.** HF datasets-server (Arrow) rows at offsets 0 and 2,693,925 match the emitted C1 and aperf values exactly.
- **Near-duplicates.** None: 291 distinct delta-stream hashes and no identical consecutive core-0 delta sequences.
- **Rights.** I read the downloaded DataCite JSON and the pinned mirror README myself. I probed the Zenodo API and got 403, which confirms the mirror route. No credentials appear in any script. build.sh reads local files only. The self-test writes only to /tmp/autocollect.
- **Novelty.** novelty.py on the record ID, the DOI and terms (sapphire, msr, aperf, residency, c-state, pmu_pub, examon, 8480, mperf) found no matching recipe, registry, ledger or downstream entry. The --type/--instrument/--archive query found 0/0/0. The vocabulary has no CPU-register type. The README's "new modality" wording overclaims; the label recorded here is `new_source`.
