# hf_olmo_power_telemetry_nvml_sm_clock_mhz_u16

Per-GPU **20 Hz NVML SM clock frequency** (`gpu_telemetry_20hz.sm_clock_mhz`)
of NVIDIA **B300 SXM6 AC** GPUs on AI2's `ai2/holmes` cluster during real
OLMo-core LLM pretraining runs (OLMo3 7B/32B, OLMoE3 41B/137B, OLMo-hybrid,
Qwen3, Qwen3-MoE, Qwen3.5; 1-8 nodes). Each value is stored as an integer MHz
in little-endian `uint16`. One sample is the complete chronological timeline
of one GPU in one run.

- Source: Hugging Face dataset
  [`jacobmorrison/olmo-training-power-telemetry`](https://huggingface.co/datasets/jacobmorrison/olmo-training-power-telemetry),
  pinned revision `2059a97dfd04d855797ea50be0387cc35021c947`
- License: **ODC-By 1.0**. The dataset card's YAML front matter has
  `license: odc-by`, and the Hub API returns `cardData.license = odc-by`, not
  gated. Attribute **AI2 / Jacob Morrison** and the dataset URL. `download.sh`
  re-checks the card's size, SHA-256 and license line on every run.
- Sibling recipes from the same repository, each reading a different file and
  quantity:
  - `hf_olmo_power_telemetry_phase_start_mono_ns_i64` (accepted):
    `phases.parquet`, int64 ns
  - `hf_olmo_power_telemetry_nvml_gpu_power_mw_u32` (accepted):
    `gpu_power_50hz.parquet`, uint32 mW

  This recipe reads `gpu_telemetry_20hz.parquet`, which neither sibling
  touches. The quantity is a clock frequency (a DVFS controller state on a
  discrete bin lattice), not a power or a timestamp.

## Instrument

From `SAMPLING.md`, the "20 Hz clocks, throttles, & HBM" row: a dedicated
`mid` sampler thread reads the SM clock, P-state, HBM power and throttle
reasons every 50 ms. That rate "Nyquist-oversamples [the] 100 ms NVML firmware
tick". The table is "fused" with 10 Hz energy-counter columns, but that does
not affect `sm_clock_mhz`:

- the footer `null_count` of `sm_clock_mhz` is 0 in every row group;
- the probes decoded `t_mono_ns` steps of 50 ms ± jitter per GPU;
- the mean run length is about 3.3 samples, consistent with a 100 ms tick read
  every 50 ms plus genuinely held clocks, not a forward-fill to a slower rate.

## Value structure (probes)

- B300 clocks lie on a ~7.5 MHz lattice (alternating 7/8 MHz steps) from the
  120 MHz idle floor to the 2032 MHz boost ceiling.
- `v8-dense7b-holmes-1node`: 113 distinct values. The mode is 2032 MHz
  (32-34 % of samples per GPU); the rest sits in a 1190-1450 MHz power-capped
  band.
- `v8-freq-mb1-holmes-4node`: 120 distinct values, with mode 2032 at 37-38 %.
- Every probed value is an integer (3,025,263 of 3,025,263).

## Selection (31 of 45 runs)

The keep rule is the same as for the accepted power sibling. `build.sh` and
`verify.sh` re-derive it from the downloaded `catalog/runs.parquet`:

| decision | rule | runs |
|---|---|---|
| keep | `cluster == ai2/holmes`, `architecture != calibration`, `telemetry_mode == tier1`, `gpu_name == NVIDIA B300 SXM6 AC`, notes without the word `fault` | 31 |
| exclude_jupiter | H100 runs: 15 MHz clock bins from 345 to 1980 MHz, a different lattice and SKU | 9 |
| exclude_calibration | `v7-calib-*` synthetic GEMM duty staircases | 2 |
| exclude_full_mirror | `telemetry_mode == full` Flight Recorder mirrors | 3 |
| exclude_fault | `v8-dense32b-holmes-8node-fault` (worker kill, 90 s idle cliff, restart) | 1 |

The `v8-freq-mb{1,4,16}` runs sweep microbatches per step (1.4 to 21.5 s per
step). They do not change GPU clocks, and no run in the catalog locks clocks.

**Fill rule (per timeline).** A GPU timeline whose most frequent value covers
at least 80 % of its samples is dropped whole. Such GPUs sat at the 2032 MHz
boost ceiling almost all job long and were never power-capped. Realized
drops (199 timelines):

- `v8-llama70b-holmes-8node-tp8`: all 64 GPUs, about 97 % at 2032
- `v8-moe296b-holmes-8node-pp4`: all 64 GPUs, 85-87 %
- `v8-moe296b-holmes-8node-pp4-sync`: all 64 GPUs
- `v8-qwen3-moe-30b-holmes-4node`: 7 of 32 GPUs

The threshold is a hard cut, so some kept timelines sit just below it. The
largest kept mode share is 0.7998 (qwen3-moe-30b, holmes-cs-aus-508 gpu6).
233 of the 913 kept samples have a mode share of at least 0.6, and the mode
is always 2032 MHz. These come from the MoE runs
(`v7-moe41b-holmes-4node-pp2`, `v8-moe41b-*`, `v8-moe137b-*` and the 25 kept
qwen3-moe GPUs), which spend 60-80 % of the job at the boost ceiling. The
dense runs mostly stay under 0.4 (329 samples are at 0.4 or more).

The exact list goes to `logs/<id>/excluded_timelines.tsv`, and `verify.sh`
re-derives it independently. This keeps the series in the DVFS-active regime
and avoids the corpus fill warning (one value ≥ 80 %).

## Download (171,970,669 bytes)

- Evidence files (102,367 B): README, DATA_DICTIONARY, SAMPLING,
  `catalog/runs.parquet`.
- The Parquet footer of each kept file: 425,878 B, each SHA-256 pinned in
  `pins.tsv`.
- The `node`, `gpu`, `t_mono_ns` and `sm_clock_mhz` column chunks of every row
  group: 171,442,424 B as exact ranges in `chunks.tsv`. `t_mono_ns` is about
  93 % of this. It is fetched only to prove chronological order and the 20 Hz
  cadence, and it is never emitted.
- Range GETs use the same stall-bounded, resumable curl loop as the power
  sibling and require HTTP 206.
- All 188 chunk SHA-256 values are pinned in `chunks.tsv`. 44 came from
  authoring probes and matched the first download. The other 144 were taken
  from that download's `downloads/<id>/chunk_sha256.tsv`, and later runs
  check against them.
- The first driver run took 225 s. It left 172,005,765 B on disk, which
  includes the hash log and the logs.

## Conversion

1. Parse the footer and check:
   - the writer, the exact 22-column schema, `num_rows` and the row groups;
   - chunk ranges equal to `chunks.tsv`;
   - decoded null counts equal to the footer `null_count`;
   - decoded `sm_clock_mhz`, `gpu` and `t_mono_ns` min/max byte-equal to the
     footer statistics.
2. A null `sm_clock_mhz` is dropped (none exist at this revision) and never
   filled. A null in any other column is fatal.
3. MHz is `int(v)`; anything other than `float(int(v)) == v` and
   `100 <= v <= 2100` is fatal. `verify.sh` instead requires
   `Decimal(repr(v))` to be integral, so any fractional value fails.
4. Concatenate the row groups in file order and split at `(node, gpu)`
   changes. Then:
   - a key that reappears is fatal;
   - each node must have GPUs 0..7, and the node count must equal the catalog;
   - `t_mono_ns` must strictly increase inside each timeline, with a median
     step of 45-55 ms. Nothing is ever sorted.
5. Apply the fill rule. Kept timelines must have at least 5,000 values and at
   least 5 distinct values, and no two samples may be duplicates.
6. Write `samples/<id>/sm_clock_mhz_u16/<run>__<short host>__gpu<N>.bin`
   (LE uint16), plus `index/<id>/samples.jsonl` with these fields: min, max,
   distinct count, mode value and share, nulls dropped, median and max
   sampling step, SHA-256.

## Realized scope

- 913 samples from 28 of the 31 kept runs: 1,112 GPU timelines minus 199
  fill-rule drops. Three runs lose all of their timelines.
- 27,465,520 values, 54,931,040 bytes.
- Samples hold 19,018 to 50,293 values (median 29,292), which is 16-42 min at
  20 Hz.
- Values span 120-2032 MHz. No nulls were dropped, and the median step is
  50.0 ms.
- build.sh, verify.sh (byte-for-byte re-derivation) and `gate.py` all pass.

## Caveats

- The 8 GPUs of a node run synchronized training, so their clock timelines
  are correlated, though not identical: each GPU's DVFS controller picks its
  own bins (different top bins per GPU in the probes). Each timeline is one
  natural record of the single series.
- Values occupy 7-11 bits (max 2032), so the high byte only takes values 0-7.
  This is the instrument's native integer MHz; uint16 is the narrowest byte
  width that holds it.
- The fill rule drops the not-power-limited regime almost entirely. Users who
  want it can lower `FILL_SHARE` in `scripts/olmo_sm_clock.py`.

## Files

- `discover.sh`, `scripts/discover_pins.py`: one-off regeneration of
  `pins.tsv` and `chunks.tsv`.
- `scripts/olmopq.py`: pure-stdlib Parquet reader (INT64, DOUBLE and
  BYTE_ARRAY; ZSTD), with `scripts/selftest_olmopq.py` as its synthetic
  round-trip self-test.
- `scripts/olmo_sm_clock.py`: the `preflight`, `build` and `verify` commands.
