# AcmeTrace Kalos per-GPU DCGM GPU-utilization uint8 development

## Outcome

Accepted `hf_acmetrace_kalos_dcgm_gpu_util_percent_u8`.

- **Source:** the official AcmeTrace release (Shanghai AI Laboratory, NSDI'24 "Characterization of Large Language Model Development in the Datacenter"), Hugging Face `Qinghao/AcmeTrace`, pinned to commit `a484f7763a7812fc72eb49b8ba865b12fe7638e1`.
- **Output:** per-GPU NVIDIA DCGM GPU utilization (`DCGM_FI_DEV_GPU_UTIL`, integer percent 0..100) of the Kalos LLM-development cluster, stored natively as uint8.
- **Novelty:** this is the first GPU or accelerator telemetry in the corpus at any width. It is also the first utilization telemetry at 8 bits. The nearest accepted families are `azure_vm2019_cpu_utilization_readings_f64` (VM CPU %) and `google_clusterdata2011_task_usage_f32` (Borg CPI/MAI). Both are cluster telemetry, but from a different instrument, quantity and width.
- **Novelty kind:** new source.

## Source and rights

- **File:** `data/utilization/kalos/GPU_UTIL.csv`, 843,403,137 bytes, sha256 `995e6a271990e3499afb2c74846e156060bac902e1a618a91b4dd58b96b59b1a` (the HF LFS oid).
- **License:** CC BY 4.0. `LICENSE.txt` at the HF repository root (18,653 bytes, sha256 `9bbc1ea9…5ee9`) is the full CC BY 4.0 legal code.
  - The repository README places it at the root alongside `data/`.
  - The HF API reports the repository as not gated and not private.
  - The README line "We encourage anyone to use the traces for academic purposes" is an encouragement, not a restriction.
  - The HF card has no license tag, so LICENSE.txt is the rights evidence.
- **Attribution:** the NSDI'24 paper (Hu et al.) and the AcmeTrace repository.
- **Privacy:** column headers are private `172.31.x.y-<gpu>` node addresses. They are not emitted; the index carries only the CSV column number and the GPU index 0..7. The user-bearing job traces are not used.

## Shape and conversion

**Source layout.** The CSV is wide:
- columns: `Time` plus 2,344 GPU columns (293 nodes × 8 GPUs);
- rows: one per 15-s timestamp, 77,402 data rows from 2023-08-15 15:30:15+08:00 to 2023-08-31 08:00:00+08:00;
- two whole-row outages: 6 h (08-18 20:00 → 08-19 02:00) and 48 h (08-19 08:00 → 08-21 08:00).

**Natural record.** The natural record is one GPU's timeline. Each column is split at blank cells (GPU not reporting) and at the two outages. Each sample is one gap-free 15-s segment of one GPU, so nothing is concatenated or imputed.

**Values.** Cells are printed `NN.0`. Each is stored unchanged as one uint8. A non-integer or out-of-range cell stops the build; none occurred, and there were no odd spellings.

**Kept segments.** A segment is kept if it has ≥1,000 values, is not constant, and is not byte-identical to an earlier kept segment. Everything dropped is listed in `filtered/<id>/dropped_segments.tsv`:
- 115 short segments (21,483 values);
- 1,021 constant segments (1,016 all-0 idle GPUs, 5 all-100);
- 0 duplicates.

**Exclusions.** The Seren cluster file and the other Kalos DCGM metrics (SM_ACTIVE, GPU_TEMP, …) are excluded. They are a different cluster or different quantities.

## Accepted output

- Primary series: `gpu_util_percent_u8` (uint8, one per file)
- Samples: 6,048 from 2,234 of 2,344 GPU columns
- Primary values: 153,490,532
- Primary bytes: 153,490,532
- Sample length: minimum 1,005, median 12,858, maximum 57,601 values
- Common lengths:
  - 1,441 values: the window between the two outages (1,697 samples, 1.6% of bytes)
  - 57,601 values: the full post-outage window (2,098 samples)
- End reasons: 3,778 time gap, 68 blank, 2,202 end of file
- Kept-value shares: 100 is 36.2%, 0 is 28.9%, 99 is 10.7%, 98 is 5.3%. All 101 values occur.
- Strict v2: STRONG
  - nearest family `nasa_pds_stardust_cida_dust_tof_spectra_u8:cida_high_delayed_u8`, fdist 0.2496, d_bf 0.398, not a clone
  - best_bf 10.67 (`zl.range_pack`)
  - transformer gap −11.55%

## Judge checks

**Gate and verify.**
- `gate.py` PASS, with no warnings.
- My own run of `verify.sh` exited 0. It independently re-derived all 6,048 segments byte for byte, the index fields, the dropped list, the stats and the manifest totals.
- `build.sh` reads only the sha256-checked local CSV.

**Bytes**, checked with stdlib Python over the index and 8 spaced samples:
- The ranges and value lattice are correct, and the plateau, idle and burst structure is real.
- Mode share per sample is ≥0.99 in only 61 samples (1.0%), nearly all idle at 0.

**Fill warning.** Strict v2's `mode_share` is the maximum over 6 probe files, and it picked one of these rare idle samples. It is justified by the source and needs no repair.

**Sample-and-hold.** 6,043 of 6,048 samples repeat every value exactly twice; the other 5 are ≥99% paired.
- The pair phase varies per GPU, independent of row parity. This matches Prometheus `query_range` resampling 30-s DCGM updates onto the published 15-s grid.
- It is native to the published file and not a recipe transform, so it is kept.
- The information cadence is effectively 30 s. The recipe README describes 15-s scrapes as stated upstream and does not mention this.

**Near-duplicates.** GPUs on the same node over the same span agree on a median ~15% of values once shared 0/100 values are excluded. zlib of 8 joined same-node GPUs is 0.83–0.98 of the per-GPU total. They are not clones. There are no byte-identical segments.

**Novelty.**
- `novelty.py` term and URL checks find only this staging recipe.
- `--type vm_telemetry` returns the Azure f64 and Borg f32 families; the instrument and archive each match 0 entries.
- The downstream registry has only the Azure CPU % (f64) and Borg CPI/MAI (f32) mirrors.

**Rights.** I read the local LICENSE.txt (CC BY 4.0 legal code) and README myself. The HF API shows `gated=False` and `private=False`. The scripts contain no credentials.
