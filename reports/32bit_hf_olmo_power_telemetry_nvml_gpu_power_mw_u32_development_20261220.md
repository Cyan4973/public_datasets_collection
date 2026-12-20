# OLMo training NVML per-GPU 50 Hz board power uint32 development

## Outcome

Accepted `hf_olmo_power_telemetry_nvml_gpu_power_mw_u32`. It collects raw per-GPU 50 Hz NVML ring-buffer board power (`NVML_TOTAL_POWER_SAMPLES`, column `gpu_power_50hz.power_w`) of NVIDIA B300 SXM6 AC GPUs on AI2's `ai2/holmes` cluster during 31 real tier1 LLM pretraining runs. Each value is stored as an exact integer number of milliwatts in little-endian uint32.

This family is distinct from the accepted sibling `hf_olmo_power_telemetry_phase_start_mono_ns_i64`. That recipe reads `phases.parquet` (CUDA-event phase start timestamps in int64 ns). This one reads a different file (`gpu_power_50hz.parquet`), a different physical quantity (board power) and a different width.

Novelty is labeled `new_content_same_modality`. Electrical power and energy series already exist at 32 bits (UCI electricity load diagrams, Energinet hourly Wh u32, AEMO BESS MW f32, ONS kW i32). This recipe brings a new instrument and regime: an on-board GPU sensor at 50 Hz during synchronized LLM training. Strict v2 rates it STRONG: nearest family `objaverse_sketchfab_gltf_skin_weight0_f32` at fdist 0.4246, d_bf 0.53, production gap −0.42%.

## Source and rights

- Source: Hugging Face dataset `jacobmorrison/olmo-training-power-telemetry`, pinned revision `2059a97dfd04d855797ea50be0387cc35021c947` (2026-12-18)
- Dataset card: 27,426 bytes, SHA-256 `5ce9d2921cdc56d05f605bb90a43496bf15eebf4a89cf89d505f760ec89e5289`. YAML `license: odc-by`; `gpu_power_50hz` is declared as a card config (`runs/*/gpu_power_50hz.parquet`).
- License: ODC-By 1.0. The Hub API at the pinned sha reports `gated: False`, `private: False`, `cardData.license: odc-by`.
- Attribution: AI2 / Jacob Morrison, plus the dataset URL (in the manifest citation).
- Also pinned: DATA_DICTIONARY.md (schema), SAMPLING.md (instrument: 119-sample driver ring buffer drained at 2 Hz) and catalog/runs.parquet (selection)

## Shape and conversion

- **Natural record:** one GPU's complete chronological 50 Hz trace for one run on one node. Rows are contiguous per (node, gpu) in the source. A new sample starts at each change point, and a key that reappears is fatal.
- **Selection** (re-derived from the catalog in build and verify): `cluster == ai2/holmes`, `architecture != calibration`, `telemetry_mode == tier1`, `gpu_name == NVIDIA B300 SXM6 AC`, and notes without the word `fault`. That keeps 31 of 45 runs. Excluded:
  - 9 Jupiter H100 runs (different SKU and power regime)
  - 2 calibration staircases
  - 3 full-mode diagnostic mirrors
  - 1 controlled-fault run
- **Download projection:** HTTP range GETs fetch only the footer and the `node`, `gpu` and `power_w` column chunks of the 31 kept files: 89,924,172 bytes instead of 1,863,199,265. Footers are SHA-pinned, and all 297 column-chunk hashes are pinned in `chunks.tsv`.
- **Decode:** pure-stdlib Parquet reader (Thrift footer; ZSTD; PLAIN dictionary plus RLE/bit-packed indices; v1/v2 pages) with a synthetic round-trip self-test. Any null is fatal. Decoded per-row-group min/max must byte-equal the footer statistics.
- **Conversion:** `mW = round(W·1000)`, fatal unless exact (`|W·1000 − mW| < 1e-6` and `mW/1000 == W`) and within 20 W to 3 kW. verify converts independently through `Decimal(repr(W))·1000`. This is a lossless return to NVML's native unsigned int milliwatt reading.
- **Not emitted:** timestamps, rack and run columns.

## Accepted output

- Runs: 31; node-runs: 139; GPUs per node: 8
- Primary samples: 1,112
- Primary values: 85,453,672
- Primary bytes: 341,814,688
- Minimum sample: 47,677 values
- Median sample: 76,388 values (about 25 min at 50 Hz)
- Maximum sample: 126,288 values
- Value range: 174,413 to 1,541,414 mW
- Distinct values per sample: 2,221 to 5,608
- Aggregate decoded SHA-256 (samples concatenated in index order): `2cd1ee142170b8a86d61b30615d4b53db192690ce7ed0e442605b62eae9f498d`

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I ran it myself. It returned `verify_ok samples=1112 values=85453672 bytes=341814688 median_values=76388.0 runs=31` (exit 0), with every chunk SHA enforced against `chunks.tsv`. `build.sh` and its scripts use only local files; the only subprocess is the local zstd CLI. No credentials appear in any script.
- **Bytes**, checked with stdlib `array`/`struct` on 8 random samples and all 1,112:
  - All values are at or above 2^16, so the width is honest.
  - gcd is 1 and about 950 of the 1,000 mod-1000 residues occur, so these are true 1 mW readings.
  - Idle sits at about 175–250 W and training at 0.8–1.3 kW.
  - The fraction of samples equal to their predecessor has median 0.33 (range 0.15–0.83).
  - The largest single-value share in any sample is 0.743, below the 0.80 fill threshold.
  - Sibling GPUs within a node have mean |diff| 46–86 W and an aligned-equal fraction of at most 0.18, so they are not duplicates. All payload hashes are distinct.
- **Independent decode cross-check** against the card's per-run "Steady GPU" node totals:
  - v8-dense32b-holmes-4node-sync: the card gives 8,587 W; the decode gives about 1,078 W per GPU, ×8.
  - v8-moe296b-holmes-8node-pp4: the card gives 6,907 W, or 863 W per GPU; the decoded steady minutes are 873–876 W.
- **Idle-heavy MoE PP4 traces:** these runs are about 87% idle, which matches the card's note that they have only about 2.5–3 min of steady state. This is genuine whole-job content and is kept untrimmed, per the collect-not-prepare rule.
- **Rights:** I read the downloaded card (hash matches the pin) and probed the live Hub API at the pinned sha.
- **Novelty:** `novelty.py` with URL and terms, plus `--type gpu_power_draw`, `--instrument "NVIDIA NVML"` and `--vocabulary`. It was run through a /tmp wrapper because the tool crashes on an unrelated malformed bracketed URL in another recipe. Results: no same type or instrument line anywhere; the only same-repository match is the i64 phases sibling; the u16 AcmeTrace DCGM GPU-power candidate was screened out earlier.
- **Strict v2:** STRONG; redundant, sibling-clone, fill and interleave lists are all empty.
