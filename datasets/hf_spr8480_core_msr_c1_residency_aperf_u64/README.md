# Intel Xeon 8480+ per-core MSR counters at 0.5 s: C1 residency and APERF (uint64)

This recipe collects raw free-running 64-bit hardware counters from every core
of a dual-socket Intel Xeon Platinum 8480+ (Sapphire Rapids) server, 112 cores
in all. The `pmu_pub` collector (Linux perf plus MSR reads) read them every
0.5 s during each measurement round. There are two primary series, both stored
as little-endian `uint64`, one sample per round:

| series | column | meaning |
|---|---|---|
| `core_c1_residency_u64` | `C1` | MSR_CORE_C1_RES. Advances at the TSC rate (~1.96e9/s) while the core idles in C1 and stays flat while it runs. |
| `core_aperf_u64` | `aperf` | IA32_APERF. Counts actual clock cycles in C0: it ramps at the core's real frequency when busy and stalls when idle. |

The two counters move in opposite directions: C1 grows while a core idles,
APERF while it is busy. The recipe stores each register exactly as read, with
no differencing.

## Source and license

- Original record: Madella, Del Vecchio, Diversi, Bartolini (Univ. Bologna),
  *Dataset for Compact Thermal and Power Models for Manycore Multichiplet
  Architectures: A Case Study on Intel Sapphire Rapids Processor*, Zenodo
  2026, v1.0.0,
  [10.5281/zenodo.24162262](https://doi.org/10.5281/zenodo.24162262). The
  related paper is CF '26, doi:10.1145/3801487.3801828.
- License: **CC BY 4.0**. The DataCite `rightsList` of the DOI gives
  "Creative Commons Attribution 4.0 International", `rightsIdentifier`
  `cc-by-4.0`, and `download.sh` re-checks it. The mirror card states
  "Original License: cc-by-4.0" with the legalcode URL. Its YAML tag reads
  `license: other`, which is the mirror's generic placeholder: the deposit
  itself is CC BY 4.0 per DataCite.
- Access: zenodo.org answers HTTP 403 to the collection network, so the files
  come from the Hugging Face byte mirror
  [Zenodo-ML/Compact-Thermal-Power-Models-Manycore-Multichiplet-Intel-Sapphire-Rapids](https://huggingface.co/datasets/Zenodo-ML/Compact-Thermal-Power-Models-Manycore-Multichiplet-Intel-Sapphire-Rapids)
  at the pinned revision `6e9c26532109ceb028289a80291133fb43e7938b`.
  `resources.tsv` pins each file by its LFS SHA-256, size, row count and
  row-group count. The mirror does not carry the record's `rounds.csv`,
  `metrics.csv` and `manifest.csv`.

## Scope: one cadence

The 3,636 rounds of the record were sampled every 10 ms to 5 s. For the eight
non-PRBS `*_core.parquet` files (588 rounds in total), a census of
`round_id`/`t`/`core` chunks (fetched by byte range at author time) gives
these median within-core read intervals:

| file | rounds | 0.1 s | 0.3 s | 0.5 s | 5 s |
|---|---|---|---|---|---|
| waves_core (380 MB) | 373 | | 70 | **290** | 13 |
| transient_core (187 MB) | 23 | 23 | | | |
| steps_core (37 MB) | 168 | | | | 168 |
| hpl_core (26 MB) | 5 | 4 | | | 1 |
| heterogeneous_core (22 MB) | 4 | 2 | | | 2 |
| idle_core (1 MB) | 3 | | | **1** | 2 |
| llm_core, nas_core | 12 | | | | 12 (3.4-5 s) |

The per-read increment of a counter scales with the read interval: about
2e8 ticks at 0.1 s against 1e10 at 5 s. Mixing cadences would therefore mix
compression regimes. The recipe keeps one cadence, 0.5 s, and only downloads
the two files that contain it:

- the 290 rounds 2012-2301 of `waves_core`, from the `LUG31_waves_cfan`
  campaign. The paper uses it for "STEPS, power model validation". Each round
  has 112 cores x 160 reads, i.e. 80 s;
- idle round 3832 of `idle_core`, 112 x 240 reads.

Realized output (build of 2026-12-22): 291 samples per series.
`core_c1_residency_u64` has 5,222,799 values (41,782,392 bytes, 881 null
reads dropped) and `core_aperf_u64` has 5,222,796 values (41,782,368 bytes,
884 null reads dropped). Samples hold 17,849-26,880 values, median 17,920.
Of the 376 rounds in the two files, 85 are excluded, all for cadence: 70 at
0.3 s and 15 at 5 s. No round failed the change-fraction or constant-sample
rule. `prbs_core.parquet` (4.94 GB, 664 rounds) is never fetched. The
download is 381,046,787 bytes in total.

Strict v2 (`zlsim.py gate`, 2026-12-22) rates both series STRONG and finds
no sibling clones. The nearest families are at feature distance 0.54
(`openbluebrain` spike times) for C1 and 0.40
(`hf_olmo_power_telemetry_phase_start_mono_ns_i64`) for aperf.

## Natural record and sample layout

One sample is one measurement round: one run of one workload, with all 112
cores logged together, like a multichannel recording session. Values keep the
stored order, core-major and then time within the core. A single core run
holds only 160-240 reads. `core_run_lengths` in the index gives the per-core
segment lengths, so downstream code can split a sample by core.

The absolute counter offsets come from machine uptime (C1 in TSC ticks since
boot, about 2^46-2^47; APERF cycles about 2^40-2^45). Values therefore jump at
every core boundary inside a sample. Within a core run, neither counter ever
decreases (this is checked).

## Conversion

- Reader: `scripts/sprpq.py`, a pure-stdlib Parquet reader copied from the
  accepted ORFEO recipes' `orfeopq.py` and extended with:
  - INT32 and DOUBLE;
  - DELTA_BINARY_PACKED (INT32/INT64), used by the parquet-cpp-arrow 21
    writer of `idle_core`;
  - BYTE_STREAM_SPLIT (DOUBLE `t`).

  `waves_core` was written by arrow 17 and uses dictionary/PLAIN pages. Both
  files use ZSTD, decompressed via Python 3.14 `compression.zstd`.
- `scripts/selftest_sprpq.py` writes a synthetic file in both writer styles
  and checks that decoding is exact and that corrupted input is rejected.
  Both build and verify run it.
- Per row group, the decoded min, max and null count of `round_id`, `t`,
  `core`, `C1` and `aperf` must equal the writer's footer statistics. At
  author time this held on waves row group 0 (fetched by range) and on the
  whole of idle_core.
- The sort order is checked, not assumed, and violations are fatal:
  - `round_id` never decreases;
  - within a round, each core appears in one contiguous run, with ascending
    core ids;
  - `t` strictly increases within a run.

  Rounds can span row groups (they do in transient_core), and the streaming
  build carries them across.
- Selection, identical in build and verify:
  - the median of all within-core `t` differences of the round is
    0.5 s ± 0.01 s;
  - each counter sample has at least 1,000 values;
  - each counter changes in at least 10% of within-core steps;
  - the sample is not constant.

  Excluded rounds are listed with their reason in
  `filtered/<id>/ingest_stats.json`.
- Null counter reads are dropped and counted per sample (`nulls_dropped`).
  They are missing MSR reads: at the first read of a core run in the arrow-21
  files, and sporadically mid-run in waves, e.g. 253 per series in waves row
  group 0. Nulls in `round_id`, `t` or `core` are fatal.
- Packing: values are written as `<u8` with no transform.
- `verify.sh` checks the SHA-256 of the pinned files and re-runs the
  self-test. It then re-derives every sample independently: whole-column
  decode, round and core-run boundaries from the decoded arrays, and counter
  values sliced by definition-level prefix counts. It compares bytes,
  SHA-256, every index field and the manifest counts, and rejects stray files
  and duplicate samples.

## Layout

```
samples/hf_spr8480_core_msr_c1_residency_aperf_u64/<series>/<family>/round_<round_id>.bin
index/hf_spr8480_core_msr_c1_residency_aperf_u64/samples.jsonl
filtered/hf_spr8480_core_msr_c1_residency_aperf_u64/ingest_stats.json
```

## Novelty

- New modality for the corpus. `novelty.py --terms sapphire msr residency
  aperf c-state 24162262` finds no recipe, registry, ledger or downstream
  match. The only hits are unrelated "msr" satellite-instrument substrings and
  a BCN "c-state" text hit.
- Nearest counter families:
  - `backblaze_drivestats_seagate_smart_lba_counters_u64`: daily lifetime
    drive totals;
  - `orfeo_hpc_net_interface_cumulative_bytes_recv_u64`: 1 Hz kernel byte
    counters;
  - `hpc_job_interconnect_traffic_counter`-type families.

  None of these is a per-core CPU register stream with idle/active slope
  switching. Strict v2 on the built bytes agrees: verdict STRONG, no
  redundant series, nearest feature distance 0.40 or more.

## Left out on purpose

- `mperf` is a near-duplicate of `aperf`.
- `tsc` is a scheduled clock.
- `C3`/`C7` are always 0 on this SKU.
- `C6` is nearly constant.
- `topdown_metrics` packs 8 u8 fields into one register.
- The perf event counters (instr, clk_*, fp_arith_*, amx_*, topdown_slots,
  ThermStat) and `temp` are other quantities.
- The 0.1 s, 0.3 s and 5 s rounds are other cadences.

## Caveats

- These are cumulative counters, which criteria.md calls weak material. Their
  information lies in the slope switches: idle versus busy, frequency changes.
  Per-step change fractions are about 90-99% in waves, and the in-round flat
  fraction cycles with the waves frequency.
- If Strict v2 flags `core_aperf_u64` as a sibling clone of the C1 series or
  of an existing counter family, drop it and keep C1.
- All 290 waves rounds have the same shape (112 x 160). Their content differs:
  the campaign cycles through five wave periods.
- The license rests on DataCite plus the mirror card, because Zenodo blocks
  this network. This is the same basis as the accepted ORFEO mirror recipes.
