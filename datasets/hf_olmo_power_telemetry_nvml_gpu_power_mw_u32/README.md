# hf_olmo_power_telemetry_nvml_gpu_power_mw_u32

Raw per-GPU **50 Hz NVML ring-buffer board power** (`NVML_TOTAL_POWER_SAMPLES`,
column `gpu_power_50hz.power_w`) of NVIDIA **B300 SXM6 AC** GPUs on AI2's
`ai2/holmes` cluster during **31 real OLMo-core LLM pretraining runs**
(OLMo3 7B/32B, OLMoE3 41B/137B/296B, OLMo-hybrid, Qwen3, Qwen3-MoE, Qwen3.5,
Llama-3-70B; 1-8 nodes). Each value is stored as an **exact integer number of
milliwatts** in little-endian `uint32`. One sample is the complete chronological
trace of one GPU in one run.

- Source: Hugging Face dataset
  [`jacobmorrison/olmo-training-power-telemetry`](https://huggingface.co/datasets/jacobmorrison/olmo-training-power-telemetry),
  pinned revision `2059a97dfd04d855797ea50be0387cc35021c947`
- License: **ODC-By 1.0** (`license: odc-by` in the dataset card's YAML front
  matter; the Hub API returns `cardData.license = odc-by`, not gated). Attribute
  **AI2 / Jacob Morrison** and the dataset URL. `download.sh` re-checks the card's
  size, SHA-256 and license line on every run.
- Sibling recipe: `hf_olmo_power_telemetry_phase_start_mono_ns_i64` (accepted)
  reads `phases.parquet` (CUDA-event phase start timestamps, int64 ns) from the
  same repository. This recipe reads a different file (`gpu_power_50hz.parquet`)
  and a different physical quantity (board power) at a different width.

## Instrument

From `SAMPLING.md`: a 119-sample (~2.36 s) driver ring buffer, drained at 2 Hz
with `nvmlDeviceGetSamples(..., NVML_TOTAL_POWER_SAMPLES)`, gives 50 Hz
(20.00 ms) samples, each a ~20-25 ms boxcar with ~5 ms firmware latency. The
publisher deduplicated the overlapping drains. Only `power_w` is emitted; the
timestamp columns (`t_mono_ns` is boxcar-shifted by -15 ms) are not.

## Selection (31 of 45 runs)

The keep set comes from `catalog/runs.parquet`, never from run names, and
`build.sh`/`verify.sh` re-derive it from the downloaded catalog:

| decision | rule | runs |
|---|---|---|
| keep | `cluster == ai2/holmes`, `architecture != calibration`, `telemetry_mode == tier1`, `gpu_name == NVIDIA B300 SXM6 AC`, notes without the word `fault` | 31 |
| exclude_jupiter | `ai2/jupiter-cirrascale-2` (H100, 700 W cap: different SKU and power regime) | 9 |
| exclude_calibration | `v7-calib-*` synthetic BF16 GEMM duty staircases | 2 |
| exclude_full_mirror | `telemetry_mode == full` Flight Recorder diagnostic mirrors (their tier1 baselines are kept) | 3 |
| exclude_fault | `v8-dense32b-holmes-8node-fault`: mid-step worker kill, 90 s idle cliff, restart | 1 |

The fault test is a word match, because the 1-node baseline's notes say
"compiled de**fault** CE".

## Download projection

The 31 kept files total 1.86 GB. `download.sh` fetches only:

- the Parquet footer of each file (exact suffix range; SHA-256 pinned in `pins.tsv`)
- the `node`, `gpu` and `power_w` column chunks of every row group (exact
  `[offset, offset+length)` from `ColumnMetaData`, starting at the dictionary
  page; listed in `chunks.tsv`)

That is 89,924,172 bytes (89,691,626 B of chunks and 232,546 B of footers),
plus about 100 KB of evidence files. Range GETs use stall-bounded curl
(`--speed-limit 1024 --speed-time 120 --retry 10`), require HTTP 206, and resume
from the bytes already in `<piece>.part`.

Chunk SHA-256 values are written to `downloads/<id>/chunk_sha256.tsv` on each
download. All 297 hashes from the first verified download (2026-12-20, every
run passed the decode preflight) are now pinned in `chunks.tsv`, so download,
build and verify all reject a chunk that does not match. This matters because the Parquet pages
carry no CRC and the ZSTD frames have no checksum. A probe flipped one byte
inside a `power_w` page during authoring, and it still decoded with the footer min/max unchanged.

## Conversion

1. Parse the Thrift footer. Check the writer (`parquet-cpp-arrow 26.0.1`), the
   exact 9-column schema, `num_rows`, the row-group count, and that the chunk
   ranges match `chunks.tsv`.
2. Decode the ZSTD pages: the PLAIN dictionary plus RLE/bit-packed indices,
   data page v1 or v2. Fail on any null. The decoded `power_w` and `gpu`
   min/max of each row group must be byte-equal to the footer statistics.
3. Compute `mW = round(W * 1000)`. Fail unless `|W*1000 - mW| < 1e-6` and
   `mW / 1000 == W`, and unless 20 W <= value <= 3 kW (so 0 < mW < 2^32).
   `verify.sh` converts independently through `Decimal(repr(W)) * 1000`.
4. Concatenate the row groups in file order and start a new sample at each
   `(node, gpu)` change. A key that reappears is fatal: no regrouping and no
   reordering. Each node must carry GPUs 0..7, and the node count must equal
   the catalog `num_nodes`.
5. Write `samples/<id>/gpu_power_mw_u32/<run>__<short host>__gpu<N>.bin`
   (LE uint32), plus `index/<id>/samples.jsonl` with min/max computed from the
   stored values, the distinct count and the SHA-256.

## Realized scope (expected)

- 1,112 samples = 139 node-runs × 8 GPUs
- 85,453,672 values, 341,814,688 bytes
- Average trace per run: 48k values (`v8-freq-mb1`) to 126k values (`v7-cp8`)

Probe on `v8-llama70b-holmes-8node-tp8`: 5,489,180 values were all exact mW,
ranging from 174,758 to 1,192,123 mW. There were 64 contiguous blocks, 12,550
distinct values, and on GPU 0 43% of consecutive samples repeat. The card's probe of
`v8-dense7b-holmes-1node` found 175,450..1,491,592 mW with 56% repeats.

## Notes and caveats

- The 8 GPUs of a node run synchronized training, so their traces are highly
  correlated. Each is still a separate natural record (one board, one sensor)
  of the same single series.
- Traces include idle, warmup, checkpoint, eval and profiler segments. These
  are part of each run's natural record and are not trimmed.
- Holmes hosts `506/526/533/548` have broken or frozen BMC wall-power sensors.
  That affects only the out-of-band tables, not the in-band NVML power used here.

## Files

- `discover.sh`, `scripts/discover_pins.py`: one-off regeneration of
  `pins.tsv`/`chunks.tsv` (tree API listings, 256 KiB footer suffix reads,
  catalog decision rule)
- `scripts/olmopq.py`: pure-stdlib Parquet reader (from the sibling recipe,
  plus DOUBLE); `scripts/selftest_olmopq.py` is its synthetic round-trip
  self-test
- `scripts/olmo_gpu_power.py`: `preflight` / `build` / `verify`
