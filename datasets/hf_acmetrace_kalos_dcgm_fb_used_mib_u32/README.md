# AcmeTrace Kalos per-GPU DCGM frame-buffer memory used (uint32 MiB)

Per-GPU NVIDIA DCGM frame-buffer memory used (`DCGM_FI_DEV_FB_USED`, integer
MiB) for the Kalos LLM-development cluster at Shanghai AI Laboratory
(A100-SXM 80GB). Prometheus scraped the values every 15 s from 2023-08-15
15:30 to 2023-08-31 08:00 (+08:00). They come from the AcmeTrace release that
accompanies the NSDI'24 paper *Characterization of Large Language Model
Development in the Datacenter* (Hu et al.).

This recipe is a sibling of the accepted
`hf_acmetrace_kalos_dcgm_gpu_util_percent_u8` recipe. It uses the same
release, but a **different file** (`FB_USED.csv`, published separately) and a
**different quantity**: memory occupancy in MiB rather than percent
utilization. The values are 5-digit plateaus up to 81,248, and 15.0% of the
kept values are above 65,535, so the native width is 32-bit. The
segmentation code is adapted from that recipe. Only the value parser, the
idle-only rule and the output width change.

## Source and rights

- Hugging Face `Qinghao/AcmeTrace`, pinned to commit
  `a484f7763a7812fc72eb49b8ba865b12fe7638e1`.
- `data/utilization/kalos/FB_USED.csv`: 1,150,709,917 bytes, sha256
  `59d90dc68a17eab03cba32453d26959b209c88ef394642c555200c5d8f26de3b`. That is
  the HF LFS oid from the `paths-info` API and the `x-linked-etag` header.
  The `960b105d…` hash in the CDN redirect path is the **xetHash**, not a
  sha256.
- License: CC BY 4.0. `LICENSE.txt` at the repository root is the full CC BY
  4.0 legal code, the same file at the same commit as in the GPU_UTIL recipe.
  The README's "encourage anyone to use the traces for academic purposes" is
  an encouragement, not a restriction. Attribution: cite the paper and the
  repository (see `manifest.toml`).
- Not fetched: the Seren `FB_USED.csv` (about 7 GB, a different cluster),
  Kalos `FB_FREE.csv` (total minus used, which is redundant), and the other
  metrics.

## Natural record and policy

The CSV is wide: one row per 15-s timestamp and one column per GPU
(`<node-ip>-<gpu>`, 2,344 GPUs on 293 nodes). It has the same layout and
timestamps as `GPU_UTIL.csv`. The natural record is one GPU's timeline.
Blank cells mean the GPU was not reporting. The file also has whole-row
outages (6 h on 08-18/19 and 48 h from 08-19 to 08-21 in the sibling file).

- Each GPU column is split at blank cells and at any timestamp step other
  than 15 s. Each sample is therefore a gap-free 15-s sequence of one GPU.
  Nothing is imputed.
- A segment is kept if it has at least 1,000 values (about 4.2 h), is not
  constant, is not **idle-only**, and is not byte-identical to an earlier
  kept segment. Idle-only means every value is ≤ 16 MiB. Such a GPU only
  toggles between the 0 and 3 MiB idle states (driver context present or
  absent), which is a binary flag stream, not memory occupancy. Dropped
  segments are listed in `filtered/<id>/dropped_segments.tsv` with a reason.
- Cells must be integer-valued in 0..81,920 MiB (A100 80GB), or the build
  fails. A larger value would mean wrong units or a mixed GPU type. Values
  are stored unchanged as little-endian uint32.
- No other selection. Plateau-heavy segments are kept. The index records
  each segment's `mode_share`, and `ingest_stats.json` records the
  mode-share quantiles, the number of segments with mode share ≥ 0.8 and
  ≥ 0.95, and the overall fill rate (filled / (filled + blank) cells).
- Node IPs are not emitted. The index records the CSV column number and the
  GPU index 0..7.

## Scripts

- `download.sh`: curl only, resumable (`-C -`, stall detection, no
  `--max-time`). Pins the size and sha256 of the CSV, LICENSE and README.
  Checks the CC BY 4.0 lines, the header (`Time,172.31.` + 2,344 columns),
  the first and last rows, and that the last row has integer MiB in range
  with at least one value above 65,535.
- `build.sh` → `scripts/build_fb_used.py`: streams the CSV with csv.reader,
  using one `array('I')` per open column run. Peak memory is about 0.6 GB.
- `verify.sh` → `scripts/verify_fb_used.py`: re-derives every sample with
  a separate bytes-level parser and checks bytes, index, dropped list, stats,
  manifest totals and degeneracy (no constant or idle-only sample, ≥ 10,000
  distinct values, top value < 80%, ≥ 1% of values above 65,535).

## Realized scope

Build on the pinned file (2026-12-23 run, about 52 s):

- 77,402 rows (15-s steps, plus two whole-row gaps of 6 h and 48 h) × 2,344
  GPU columns. Fill rate 0.9113 (165,342,782 filled cells, 16,087,506 blank).
- **5,630 samples, 609,421,872 bytes, 152,355,468 uint32 values**, from
  2,230 of the 2,344 GPU columns. Lengths range from 1,005 to 57,601 values,
  with a median of 15,360. End reasons: 3,354 time gap, 2,205 end of file,
  71 blank cell.
- Values range from 0 to 81,248 MiB, with 59,532 distinct values. 21.9% of
  values are 0 and 1.6% are 3 (idle states). 15.0% are above 65,535. The
  most frequent nonzero values are job allocation plateaus (72,744, 75,120,
  72,672, 72,168 MiB, each 0.7–0.9%). There are 6,354,155 adjacent changes
  (4.2% of steps).
- Dropped: 1,409 constant segments with 11,885,028 values (880 at 0 MiB,
  54 at 3 MiB, the rest exact whole-segment allocations such as 72,744 or
  75,120), 28 idle-only segments with 1,046,424 values, 111 short segments
  with 19,573 values, and 2 byte-identical duplicates with 36,289 values.
- Per-segment mode-share quantiles: p10 0.041, p25 0.087, median 0.163,
  p75 0.361, p90 0.723, p99 0.972. 348 segments (6.2%) have mode share ≥ 0.8
  and 90 (1.6%) have mode share ≥ 0.95. These near-constant segments are
  kept, not cherry-picked out: they are long job plateaus, or idle stretches
  with a short burst of real activity. Only exactly constant segments and
  idle-only (≤ 16 MiB) segments are dropped.
- No odd cell spellings: every filled cell was canonical `<digits>.0`.
