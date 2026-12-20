# AcmeTrace Kalos per-GPU DCGM GPU utilization (uint8)

Per-GPU NVIDIA DCGM utilization (`DCGM_FI_DEV_GPU_UTIL`, integer percent
0..100) for the Kalos LLM-development cluster at Shanghai AI Laboratory. The
values were scraped by Prometheus every 15 s from 2023-08-15 15:30 to
2023-08-31 08:00 (+08:00). They come from the AcmeTrace release that
accompanies the NSDI'24 paper *Characterization of Large Language Model
Development in the Datacenter* (Hu et al.).

## Source and rights

- Hugging Face `Qinghao/AcmeTrace`, pinned to commit
  `a484f7763a7812fc72eb49b8ba865b12fe7638e1`.
- `data/utilization/kalos/GPU_UTIL.csv`: 843,403,137 bytes, sha256 `995e6a27…b59b1a`
  (the HF LFS oid).
- License: CC BY 4.0. `LICENSE.txt` at the repository root is the full CC BY
  4.0 legal code. The README's "encourage anyone to use the traces for
  academic purposes" is an encouragement, not a restriction. Attribution:
  cite the paper and the repository (see `manifest.toml`).

## Natural record and policy

The CSV is wide: one row per 15-s timestamp and one column per GPU
(`<node-ip>-<gpu>`, 2,344 GPUs on 293 nodes). The natural record is one GPU's
timeline. Blank cells mean the GPU was not reporting. Coverage grows from 317
GPUs at the start to 2,344 by 08-26. The file also has whole-row outages,
a 6-hour gap on 08-18/19 and a 48-hour gap from 08-19 to 08-21.

- Each GPU column is split at blank cells and at any timestamp step other
  than 15 s. Each sample is therefore a gap-free 15-s sequence of one GPU.
  Nothing is imputed.
- A segment is kept if it has at least 1,000 values (about 4.2 h), is not
  constant, and is not byte-identical to an earlier kept segment. Dropped
  segments are listed in `filtered/<id>/dropped_segments.tsv`.
- Cells must be integer-valued in 0..100, or the build fails. They are
  stored unchanged as uint8.
- Node IPs are not emitted. The index records the CSV column number and the
  GPU index 0..7.

Excluded: the Seren cluster file (different hardware and workload mix) and
the other Kalos DCGM metrics (SM_ACTIVE, GPU_TEMP, ...). Those are different
quantities.

## Scripts

- `download.sh`: curl only, resumable. Pins the size and sha256 of the CSV,
  LICENSE and README. Checks the CC BY 4.0 lines, the header (`Time` + 2,344
  `172.31.x.y-g` columns), and the first and last rows.
- `build.sh` → `scripts/build_gpu_util.py`: streams the CSV with csv.reader,
  using one `array('B')` per column.
- `verify.sh` → `scripts/verify_gpu_util.py`: re-derives every sample with
  a separate bytes-level parser and checks bytes, index, dropped list, stats,
  manifest totals and degeneracy.

## Realized scope (build of 2026-12-20)

- 77,402 data rows. Two whole-row time gaps: 6 h (2023-08-18 20:00 →
  08-19 02:00) and 48 h (2023-08-19 08:00 → 08-21 08:00). 165,280,532
  filled cells and 16,149,756 blank cells.
- 6,048 kept samples from 2,234 of the 2,344 GPU columns, totalling
  153,490,532 values (= bytes). Lengths: median 12,858, min 1,005,
  max 57,601. Segment end reasons: 3,778 time gap, 68 blank, 2,202 end of
  file.
- Dropped: 115 short segments (21,483 values), 1,021 constant segments
  (11,768,517 values, mostly idle GPUs at 0), 0 duplicates.
- Kept-value shares: 28.9% are 0 and 36.2% are 100. All 101 values 0..100
  occur. There were no odd cell spellings and no non-integer cells.

## Notes

- Distribution: the values are bimodal, with long plateaus at 95–100 and idle
  runs at 0, plus bursty mid values at checkpoint, evaluation and job
  boundaries. `ingest_stats.json` reports the shares of 0 and 100.
