# AcmeTrace Kalos DCGM frame-buffer memory used uint32: development report

## Outcome

Accepted `hf_acmetrace_kalos_dcgm_fb_used_mib_u32` from the pinned AcmeTrace release (Shanghai AI Laboratory, NSDI'24).

This recipe is a sibling of the accepted `hf_acmetrace_kalos_dcgm_gpu_util_percent_u8` but a distinct family. That recipe preserves DCGM GPU-utilization percent (0..100) from `GPU_UTIL.csv`. This one preserves DCGM frame-buffer memory occupancy in integer MiB from the separately published `FB_USED.csv`. The value structure is plateau-heavy: 5-digit job allocations, allocator jitter of a few MiB, and idle 0/3 MiB states. The range reaches 81,248 MiB, so the native width is 32-bit. No GPU memory-occupancy family exists locally or downstream at any width.

## Source and rights

- Source: Hugging Face `Qinghao/AcmeTrace`, commit `a484f7763a7812fc72eb49b8ba865b12fe7638e1`
- File: `data/utilization/kalos/FB_USED.csv`
- Size: 1,150,709,917 bytes
- SHA-256 (HF LFS oid): `59d90dc68a17eab03cba32453d26959b209c88ef394642c555200c5d8f26de3b`
- License: CC BY 4.0. `LICENSE.txt` is at the root of the same dataset repository (18,653 bytes, sha256 `9bbc1ea9…5ee9`) and is the full legal code. The same file is pinned by the accepted sibling.
- The README's "We encourage anyone to use the traces for academic purposes" is an encouragement, not a restriction.
- Attribution: Hu et al., *Characterization of Large Language Model Development in the Datacenter*, USENIX NSDI 2024, plus the AcmeTrace repository.
- Not fetched: the Seren `FB_USED.csv` (a different cluster), Kalos `FB_FREE.csv` (redundant complement), and the other metrics.

## Shape and conversion

The CSV is wide: one row per 15-s Prometheus scrape (77,402 rows) and one column per GPU (2,344 columns named `172.31.x.y-<0..7>`). A cell is blank (not reporting) or an integer MiB printed as `NNNNN.0`.

- Natural record: one GPU column over one contiguous reporting segment.
- Segments split at blank cells and at the two whole-row outages (6 h on 08-18/19 and 48 h on 08-19/21), so each sample is gap-free at 15 s.
- Each cell's exact integer is stored unchanged as little-endian uint32. Any non-integer cell, or any cell outside 0..81,920 MiB, makes the build fail. There were 0 non-canonical spellings.
- Dropped and listed in `dropped_segments.tsv`:
  - segments under 1,000 values: 111
  - constant segments: 1,409 (880 at 0 MiB, 54 at 3 MiB, the rest exact whole-run allocations)
  - idle-only segments, all values ≤ 16 MiB, i.e. only 0/3 toggling: 28
  - byte-identical repeats: 2
- Node IPs are not emitted.

## Accepted output

- Primary series: `fb_used_mib_u32` (uint32, little-endian)
- Samples: 5,630, from 2,230 of 2,344 GPU columns
- Values: 152,355,468
- Bytes: 609,421,872
- Sample length: min 1,005, median 15,360, max 57,601 values
- Value range: 0..81,248 MiB, 59,532 distinct values
- Share of 0: 21.87%; share of 3: 1.6%; share above 65,535: 14.98%
- Top nonzero plateaus: 72,744, 75,120, 72,672 and 72,168 MiB (0.7–0.9% each)
- Adjacent changes: 6,354,155 (4.2% of steps)
- Per-segment mode share: median 0.163, p90 0.723, p99 0.972. 348 segments have mode share ≥ 0.8; they are kept as natural plateaus.
- Strict v2: STRONG. Nearest family `gbif_occurrence_2024_coordinate_sample:gbif_phylum_key_u32`, fdist 0.6176 (not a clone); best_bf 38.74 with top op `zl.range_pack`; production gap -5.0%. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I ran `verify.sh` myself (67 s, exit 0). Its independent bytes-level parser matched every sample, every index field, the dropped list, the stats and the manifest totals.
- **Bytes:** I decoded 8 random samples with `struct`.
  - They show genuine integer-MiB plateaus, allocator jitter (+2/+4/+6 MiB deltas), job steps, and brief checkpoint-style dips.
  - Byte lane 3 is always 0 and lane 2 is {0,1}: a 17-bit quantity, for which u32 is the minimal honest width.
- **GPU model:** per-column maxima cluster at 81,240–81,248 MiB. 1,751 of 2,230 columns reach ≥ 80,000 MiB, and there is no 40 GB sub-population.
- **Near-duplication:** I compared GPU0 with 3 same-node siblings on 12 random nodes over the 57,601-value window.
  - Median exact position-wise equality is 0.151.
  - zlib on a concatenated pair is 0.994 of the two compressed separately.
  - The 8 GPU timelines of a node are therefore not redundant.
- **Independent parse:** my own parser matched 4 samples (first, ⅓, ½ and last index rows) against the raw CSV, including the cells just before and after each segment boundary.
- **Rights:** the local `LICENSE.txt` is the CC BY 4.0 legal code with sha256 `9bbc1ea9…`, at the root of the same repository that holds the data. No credentials appear in any script, and `build.sh` uses local files only.
- **Novelty:**
  - `novelty.py --url` crashes on a malformed corpus URL (a tool bug), so I grepped all manifests for `Qinghao`/`AcmeTrace`: only the GPU_UTIL sibling matches, and it uses a different file and quantity.
  - The term searches (FB_USED, framebuffer, gpu memory, dcgm, nvml, gpu) found no GPU memory family downstream.
  - `--type/--instrument/--archive` returned 0/0/0.
