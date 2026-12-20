# OLMo training NVML per-GPU 20 Hz SM clock uint16 development

## Outcome

Accepted `hf_olmo_power_telemetry_nvml_sm_clock_mhz_u16`.

- **What it collects:** the per-GPU 20 Hz NVML streaming-multiprocessor clock frequency (`gpu_telemetry_20hz.sm_clock_mhz`) of NVIDIA B300 SXM6 AC GPUs on AI2's `ai2/holmes` cluster, during real tier1 OLMo-core / OLMoE / Qwen3 / Qwen3.5 pretraining runs.
- **Storage:** each value is the instrument's native integer MHz, stored as little-endian uint16.

This is the third recipe from this Hugging Face release. It reads a table that neither accepted sibling touches:

| Recipe | File | Content |
|---|---|---|
| `hf_olmo_power_telemetry_phase_start_mono_ns_i64` | `phases.parquet` | int64 ns phase timestamps |
| `hf_olmo_power_telemetry_nvml_gpu_power_mw_u32` | `gpu_power_50hz.parquet` | uint32 mW board power from the 50 Hz ring buffer |
| this recipe | `gpu_telemetry_20hz.parquet` | SM clock from the 20 Hz `mid` sampler thread |

The quantity is also different: a DVFS controller clock state on a discrete bin lattice. Under the 1,100 W cap it is anti-correlated with power, but it is not derivable from the power trace.

Novelty is labelled `new_quantity`. No GPU clock-frequency series exists at any width, locally or downstream. Strict v2 rates it STRONG: the nearest family is `tr_train:openf1_control_state` at fdist 0.6146 (d_bf 0.64, c_top3 0.71), with best_bf 6.83, top op `zl.tokenize_numeric_sorted` and gap_pct 16.75.

## Source and rights

- **Source:** Hugging Face dataset `jacobmorrison/olmo-training-power-telemetry`, pinned revision `2059a97dfd04d855797ea50be0387cc35021c947`.
- **Dataset card:** 27,426 bytes, SHA-256 `5ce9d2921cdc56d05f605bb90a43496bf15eebf4a89cf89d505f760ec89e5289`. It has YAML `license: odc-by`, and `gpu_telemetry_20hz` is a declared config (`runs/*/gpu_telemetry_20hz.parquet`). The card has no other terms.
- **License:** ODC-By 1.0. A live Hub API probe of the pinned sha returns `gated=False`, `private=False` and `cardData.license=odc-by`.
- **Attribution:** AI2 / Jacob Morrison plus the dataset URL (given in the manifest citation).
- **Also pinned:** `DATA_DICTIONARY.md` (schema), `SAMPLING.md` ("Nyquist-oversamples 100 ms NVML firmware tick"; a dedicated `mid` thread reads SM clock at 50 ms) and `catalog/runs.parquet` (selection).

## Shape and conversion

- **Natural record:** one GPU's complete chronological 20 Hz clock timeline in one run. Rows are contiguous per (node, gpu) in the source; a key that reappears is fatal.
- **Selection** (re-derived from the catalog in build and verify): `cluster == ai2/holmes`, `architecture != calibration`, `telemetry_mode == tier1`, `gpu_name == NVIDIA B300 SXM6 AC`, and notes without `fault`. This keeps 31 of 45 runs. Excluded:
  - 9 H100 runs, which use a different 15 MHz lattice
  - 2 calibration staircases
  - 3 full-mode mirrors
  - 1 controlled-fault run
- **Fill rule:** GPU timelines with one value at ≥80% are dropped whole and listed in `logs/<id>/excluded_timelines.tsv`. 199 timelines were dropped, all with mode 2032 MHz and shares 0.806-0.998:
  - all 64 GPUs of `v8-llama70b-holmes-8node-tp8`
  - all 64 of `v8-moe296b-holmes-8node-pp4`
  - all 64 of `v8-moe296b-holmes-8node-pp4-sync`
  - 7 of 32 GPUs of `v8-qwen3-moe-30b-holmes-4node`
- **Download projection:** range GETs fetch only the footer and the node / gpu / t_mono_ns / sm_clock_mhz chunks. That is 171,970,669 bytes in total (102,367 evidence + 425,878 footers + 171,442,424 chunks), instead of the 939,523,167-byte files. `t_mono_ns` is 158,082,246 bytes (92.2%) and is used only to prove strict order and the 50 ms cadence. All 188 chunk hashes are pinned.
- **Decode:** a pure-stdlib Parquet reader (Thrift footer; ZSTD; PLAIN dictionary plus RLE/bit-packed hybrid; v1/v2 pages) with a synthetic round-trip self-test. Decoded per-row-group min/max must byte-equal the footer statistics, and decoded null counts must equal the footer `null_count`, which is 0 everywhere.
- **Conversion:** `int(v)` with `float(int(v)) == v` asserted and values required to lie in 100-2100 MHz. verify converts independently via `Decimal(repr(v))`. Nothing is sorted, filled or interpolated.

## Accepted output

- **Runs:** 31 kept; 28 contribute samples. There are 139 node-runs, giving 1,112 GPU timelines, of which 199 were excluded by the fill rule.
- **Primary samples:** 913. **Primary values:** 27,465,520. **Primary bytes:** 54,931,040.
- **Sample sizes:**
  - minimum 19,018 values
  - median 29,292 values (about 24 min at 20 Hz)
  - maximum 50,293 values
- **Value range:** 120-2032 MHz. The corpus has 122 distinct values: the 120 idle floor plus 121 lattice points from 1132 to 2032, with alternating 7/8 MHz gaps.
- **Distinct values per sample:** 11-117 (median 99).
- **Mode share:** 0.239-0.7998 (median 0.337); the mode is always 2032. Globally, 39.8% of values are at 2032 and 2.7% at 120.
- **Timing:** median sampling step 50.0 ms. max_step_ns ranges from 0.43 s to 20.86 s (median 2.50 s); gaps are left unfilled.
- **Nulls dropped:** 0.
- **Aggregate decoded SHA-256** (samples concatenated in index order): `02184e1e8715c1adeef5e55989cc2775749e75ec4fb283123a674c53cba30732`.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I ran it myself and it exited 0 in 38 s with `verify_ok samples=913 fill_excluded=199 values=27465520 bytes=54931040 median_values=29292 runs=31`. `build.sh` uses only local files; the only subprocess is the local zstd CLI. No credentials appear in any script.
- **Independent decode:** I wrote my own Thrift-compact / ZSTD / RLE-dictionary page decoder in `/tmp`, without using the recipe's `olmopq.py`. On `v8-dense7b-holmes-1node`, `v7-dense32b-holmes-4node-cp8` and `v8-qwen3-moe-30b-holmes-4node`:
  - decoded row counts equal the footer `num_rows`, with 0 nulls and 0 non-integers;
  - every emitted sample is a contiguous slice of the decoded column;
  - the two complete runs are fully covered, and in the qwen3-moe run the 7 excluded GPUs account for the other 285,783 rows.
- **Bytes**, checked with stdlib `array` on 8 random samples and all 913:
  - Each timeline shows an idle prefix at 120 MHz (median 786 values), a power-capped band wandering in ±7/15/30 MHz steps, and the 2032 ceiling in low-power gaps.
  - The adjacent-equal fraction is 0.649-0.879, consistent with a 100 ms firmware tick read at 50 ms, with runs of 1, 3 and 4 present. This is native oversampling, not a synthetic upsample.
  - Values exceed 255 and need up to 11 bits, so the width is honest.
  - All payload hashes are distinct. Sibling GPUs in a node have aligned-equal fraction median 0.40, max 0.75 over 3,180 pairs, so they are not duplicates.
  - The lowest-diversity kept samples (11-12 distinct values) are qwen3-moe GPUs near the boost ceiling with genuine DVFS dips.
- **Rights:** I read the downloaded card (its hash matches the pin) and probed the live Hub API at the pinned sha.
- **Novelty:** `novelty.py` run with the URL and terms, plus `--type gpu_sm_clock_frequency`, `--instrument "NVIDIA NVML"` and `--vocabulary`. It went through a `/tmp` wrapper because the tool crashes on an unrelated malformed URL in another recipe. Results:
  - no same type or instrument line anywhere;
  - no downstream term match;
  - the only same-repository matches are the two siblings, which read different files.
- **Strict v2:** STRONG; redundant, sibling-clone, fill and interleave lists are all empty.
- **Non-blocking note:** the README/manifest text says time gaps are "up to ~0.8 s probed", but realized gaps reach 20.9 s. They are unfilled and recorded per sample as `max_step_ns`.
