# Acme Trace (Shanghai AI Lab LLM-Development Datacenter, NSDI'24; HF Qinghao/AcmeTrace, CC BY 4.0): Kalos Cluster Per-GPU NVIDIA DCGM Board Power Draw at 15-s Prometheus Cadence, 2023-08-15 to 2023-08-31, Native 0.1 W Lattice as Integer Deciwatts, UInt16, One GPU Timeline per Sample

- Candidate id: `hf_acmetrace_kalos_dcgm_gpu_power_deciwatt_u16`
- Width: uint16
- Quantity: GPU board power draw (DCGM_FI_DEV_POWER_USAGE) in watts with one decimal, as exported in POWER_USAGE.csv, stored exactly as integer deciwatts. Probe range 56.8-551.5 W, so 568-5515 deciwatts.
- Source: https://huggingface.co/datasets/Qinghao/AcmeTrace
- Resources: https://huggingface.co/datasets/Qinghao/AcmeTrace/resolve/a484f7763a7812fc72eb49b8ba865b12fe7638e1/data/utilization/kalos/POWER_USAGE.csv, https://huggingface.co/datasets/Qinghao/AcmeTrace/resolve/a484f7763a7812fc72eb49b8ba865b12fe7638e1/LICENSE.txt
- License: CC-BY-4.0
- License evidence: https://huggingface.co/datasets/Qinghao/AcmeTrace/resolve/a484f7763a7812fc72eb49b8ba865b12fe7638e1/LICENSE.txt
- License quote: LICENSE.txt at the repository root is the CC BY 4.0 legal code ('Attribution 4.0 International ... Creative Commons Attribution 4.0 International Public License'). The accepted hf_acmetrace_kalos_dcgm_gpu_util_percent_u8 already uses it as rights evidence for the same release.
- Natural record: One per-GPU column ('<node-ip>-<gpu>') of POWER_USAGE.csv: that GPU's complete time-ordered nonempty power readings over the 17-day Kalos window, rows at 15 s. This mirrors the accepted GPU_UTIL recipe's sample definition.
- Estimated samples: 2,300
- Estimated primary values: 140,000,000
- Estimated download bytes: 929,567,543
- Estimated primary bytes: 280,000,000
- Decode path: Download the single CSV with curl -C - (929,567,543 B, HF LFS sha256 pin). Stream it in Python with csv.reader: the header gives 2,344 GPU columns. For each column, collect nonempty cells in row order and convert round(Decimal(cell)*10) to uint16. Write one file per GPU. Memory can be bounded by spilling per-column buffers to disk.
- Novelty kind: new_quantity
- Measurement type: accelerator_board_power_telemetry
- Instrument line: NVIDIA DCGM exporter via Prometheus (Shanghai AI Lab Kalos cluster)
- Archive collection: huggingface.co/datasets/Qinghao/AcmeTrace
- Novelty evidence: The vocabulary has no GPU board-power type: vm_telemetry holds CPU utilization f64/f32 and GPU util u8, and energy_load_series is household or appliance loads. --terms POWER_USAGE gpu_power matches only the OLMo gpu_power_50hz u32 staging recipe, a different source and width. The only accepted recipe from this release reads GPU_UTIL.csv (u8 percent), a different file and quantity. No local 16-bit family carries accelerator power.
- Homogeneity: One cluster (Kalos, A100-class), one DCGM field, one 15-s scrape cadence and one 0.1 W lattice. Seren (a different cluster and 5.7 GB file) is excluded. Probe of the first 2,987 rows (278 nearly full GPU columns, 597k values): 4,356 distinct values, median 206.7 W. Deltas are 0 for 63% (DCGM refresh slower than the scrape, so readings repeat), then +/-3, +/-1 and +/-4 deciwatts. zlib 2.49x.
- Risks: (1) Strict v2 is the main risk: piecewise-constant noisy integer power at u16 may sit near other load or power families (epa_campd_hourly_unit_gross_load_mw_u16, edinburgh mains apparent power, LCL smart meter). The 63% stale-repeat structure and the bimodal idle/training levels are the distinguishing features. (2) Large single download (930 MB) for about 280 MB kept. (3) Many GPU columns are sparse (jobs start and stop), so very short columns below 1,000 values should be dropped or the median floor checked. (4) Second recipe from the AcmeTrace release (different file and quantity).
- Probe evidence: 2026-12-20. HF API tree lists data/utilization/kalos/POWER_USAGE.csv at 929,567,543 B. A range GET (-L, 302 to CDN, 206) of bytes 0-12,000,000 gave a header of 2,345 columns (Time + 2,344 GPUs) and 2,987 rows from 2023-08-15 15:30:15+08:00. All values have one decimal ('404.9', '390.7', '64.1'). Min 56.8 W, max 551.5 W. FB_USED, the alternative 16-bit quantity, was rejected because it reaches 80,998 MiB, above u16.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_16bit/scout.20261220_123939_999631.jsonl`).
