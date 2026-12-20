# ibl_bwm_pykilosort_spike_sample_index_u32

IBL Brain-Wide Map Neuropixels 1.0 population spike trains from IBL's **2024
full-dataset spike-sorting re-run (pykilosort 1.7.0)**. For every spike the
sorter detected on one probe insertion, the 30 kHz AP-band **sample index**
at which it occurred (ALF `spikes.samples`) is kept. All units are merged, in
native non-decreasing order. There is one sample per probe insertion, stored
as little-endian **uint32**.

## Source and license

- Bucket: `ibl-brain-wide-map-public` (AWS Open Data Sponsorship Program),
  anonymous HTTPS: <https://ibl-brain-wide-map-public.s3.amazonaws.com/>
- Registry entry: <https://registry.opendata.aws/ibl-brain-wide-map/>. Its
  YAML (<https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/ibl-brain-wide-map.yaml>)
  declares `License: CC-BY 4.0` for `arn:aws:s3:::ibl-brain-wide-map-public`.
  `download.sh` re-fetches it on every run and checks both strings.
- Attribution: International Brain Laboratory, *A Brain-Wide Map of Neural
  Activity during Complex Behaviour*.

## Which sorter output (one generation process)

An insertion folder `data/<lab>/Subjects/<subject>/<date>/<nnn>/alf/probeNN/`
can hold several spike-sorting outputs:

| Location | What it is | Used |
|---|---|---|
| `pykilosort/#2024-05-06#/` | IBL's 2024-05 re-run of pykilosort **1.7.0** on the full dataset | **yes** |
| `pykilosort/` (no revision) | earlier outputs of mixed pykilosort builds (ibl_1.2.x–1.4.x, some without a log; some rewritten in 2026-12) | no |
| `pykilosort/#2024-03-22#/`, `#2022-08-04#/` | other revision folders | no |
| `spikes.samples` directly in `alf/probeNN/` | older sorter output | no |

The BWM release page's changelog
(<https://docs.internationalbrainlab.org/notebooks_external/2025_data_release_brainwidemap.html>,
entry **"2024-05-15 Spike-sorting re-run"**) says: "we decided to re-run the
latest spike sorting version on the full dataset to get the state of the art
sorting results and ensure consistency on the full datasets. ... The new run
yielded many more units". Each re-run folder has its own
`_ibl_log.info_pykilosort.<uuid>.log`, whose first line is `Starting
Pykilosort version X`. A few `#2024-05-06#` folders were sorted with 1.7.1
or 1.7.2. The recipe pins the log of every selected insertion and requires
**exactly 1.7.0** in download, build and verify.

## What is collected

| | |
|---|---|
| Natural record | one probe insertion: the complete `alf/probeNN/pykilosort/#2024-05-06#/spikes.samples.<uuid>.npy` |
| Samples | 24 insertions, 24 distinct mice, 10 labs |
| Values | ~243 M spike indices (4.1–13.3 M per insertion, median ~10.4 M) |
| Primary bytes | ~972 MB (uint32; under the 1 GB cap) |
| Download | ~1.96 GB: 24 uint64 NPY files of 33–107 MB (1.94 GB), 24 pykilosort logs (13 MB), 24 SpikeGLX `.ap.meta` files (0.4 MB) |

Each value is an integer count of 30 kHz clock ticks since the start of the
raw SpikeGLX recording. The vector is non-decreasing, with ties where two
units fire on the same sample. The selected recordings last 37–95 min, so
values stay below ~1.71e8 (< 2^28). The mean inter-spike gap is 7–26 samples.

Labs: angelakilab 3, churchlandlab_ucla 1, cortexlab 7, danlab 5,
hausserlab 1, hoferlab 1, mainenlab 2, mrsicflogellab 1, steinmetzlab 2,
wittenlab 1.

Not collected: `spikes.times` (the same fact as float64 seconds after clock
alignment), `spikes.clusters` and `spikes.templates` (small unit labels),
amplitudes and depths, and every other ALF dataset.

## Selection (discover.sh, run once on 2026-12-20, pinned in sources.tsv)

1. Anonymous ListObjectsV2 with keyset continuation over
   `data/<lab>/Subjects/` for the 12 labs returned 258,311 keys.
2. Match only `alf/probe0N/pykilosort/#2024-05-06#/spikes.samples.<uuid>.npy`
   (695 insertions). This ignores the 1,434 unrevisioned pykilosort keys, the
   89 keys in other revision folders and the 190 top-level keys.
3. Require exactly one samples file, exactly one
   `_ibl_log.info_pykilosort.<uuid>.log` in the same `#2024-05-06#` folder
   and exactly one `raw_ephys_data/probe0N/*.ap.meta` (693 remain).
4. **Size window.** The samples files (uint64) of the 693 eligible
   insertions are distributed as follows:

   | p0 | p5 | p10 | p25 | p50 | p75 | p90 | p95 | max |
   |---|---|---|---|---|---|---|---|---|
   | 33.2 MB | 98.2 | 121 | 163 | 223 | 307 | 373 | 456 | 647 MB |

   The median is about 28 M spikes, or about 111 MB of uint32 per
   insertion. At 24 insertions or more, the 1 GB primary cap requires a mean
   below about 83 MB of uint64. A window around the central range
   (163–307 MB) would therefore allow only about 6–8 insertions. The window
   is **30–115 MB, percentile 0.0–8.2** of the distribution (57
   insertions).
5. Gate the metas: `typeThis=imec`, `imSampRate` within 1 Hz of 30000,
   `nSavedChans=385`, `snsApLfSy=384,0,1`, and probe type 0 (Neuropixels
   1.0). Six Phase 3A probes fail.
6. Gate the log heads: the version line must read 1.7.0. Four insertions
   (1.7.1 or 1.7.2) fail.
7. Exclude subjects CSH_ZAD_001 and DY_008, which are the DANDI:000409
   sessions used by `dandi_ibl_bwm_spike_amplitudes_f64`.
8. Keep one insertion per subject, the subject's smallest eligible one.
   Coverage comes first: take the smallest subject of every lab (10 labs;
   churchlandlab and zadorlab have no subject in the window). The remaining
   14 slots go to the globally smallest remaining subjects. Selection fails
   if the uint32 output would exceed 990,000,000 bytes.
9. Result: 24 files of 33.2–106.5 MB. Measured against the eligible
   distribution, the smallest is at percentile 0.0, the median at 2.6 and
   the largest at 6.6.

## Conversion

`scripts/ibl_spikes.py build`:

- Every source key must lie in `/pykilosort/#2024-05-06#/`, and the pinned
  log must report pykilosort 1.7.0.
- Parse the NPY header (v1 or v2/v3). Require `descr '<u8'`,
  `fortran_order False`, a 1-D shape and a payload of exactly 8·N bytes.
  Decode with `array('Q')`.
- Require the vector to be non-decreasing, non-constant and at least 1,000
  values long. Every value must be below 2^32 and below the recording length
  (`fileSizeBytes / 770` from the meta).
- Write `array('I', values)` as little-endian uint32. This is a lossless
  narrowing: the upper four bytes of every source uint64 are zero.
- A violation **fails the build**. Nothing is clipped, sorted, deduplicated
  or offset.
- Each `samples.jsonl` row records `sorter` (`pykilosort`),
  `sorter_version` (`1.7.0`), `revision` (`#2024-05-06#`) and
  `sorter_log_key`.

## Verification

`verify.sh` checks the output independently:

- It checks every source key for `/pykilosort/#2024-05-06#/` (exactly two
  `#`).
- It re-derives the sorter version from the ANSI-stripped log line, which
  must equal exactly `1.7.0`.
- It parses each NPY header with a regex instead of `ast`, decodes with
  `struct`, and compares every stored uint32 to its source uint64.
- It re-derives the meta gate by regex.
- It re-checks ordering, the recording-length bound, tie counts, min/max,
  SHA-256, the index fields (including `sorter_version` and `revision`),
  duplicates, one subject per sample, the manifest totals and lab coverage
  (at least 10 labs).

## Download integrity

Each file is pinned by key, size and ETag.

- URLs send `#` as `%23`. A raw `#` would be dropped as a URL fragment.
- Locally, `#2024-05-06#` becomes `rev_2024-05-06`. Any other `#` in a key
  is fatal.
- The response ETag must equal the pin.
- The content ETag is recomputed locally. Single-part objects use a plain
  MD5. For multipart ETags (`-N`), the check tries every part size
  consistent with the file size and N: 8/16/32/64… MiB first, then other
  whole MiB and whole MB. It fails only if none reproduces the pin. The
  listed part counts are consistent with 8 MiB parts.
- The log version line, the NPY structure and the series invariants are
  checked before a `.part` file is renamed.
- Transfers use `curl -fL -C - --retry 10 --speed-limit 1024
  --speed-time 120` (resumable, stall-based, no `--max-time`).

## Questionable points

- **Low-tail selection (forced)**: the selected insertions are the
  lowest-spike-count re-run insertions (percentile 0–6.6 by file size). The
  recordings themselves are of typical length (37–95 min), so the bias is
  toward lower unit yield, i.e. sparser streams: mean gaps of 7–26 samples,
  against about 4–5 at the median. The constraints of at least 24
  insertions, at least 10 labs, one per subject and under 1 GB of output
  cannot be met near the median. danlab DY_018 (4.1 M spikes, 33 MB) is the
  distribution minimum.
- **Near the cap**: the build of 2026-12-20 produced 971,932,880 bytes
  (242,983,220 values) of primary output, close to the 1 GB limit.
- **Width**: the source dtype is uint64 and the output is uint32. The
  narrowing is lossless and asserted per value. The content needs 26–28
  bits (global max 170,847,997).
- **Ties**: equal consecutive indices make up 2.7–7.3% of values in most
  insertions. wittenlab ibl_witten_29 is an outlier at 15.7% (1.85 M of
  11.8 M).
- **Strict v2 (run 2026-12-20, verdict OK, no clone)**: the nearest
  neighbour is the Prophesee event-timestamp stream `event_t_us_u32`
  (TR OOD, and the local `dataverse_microsphere_prophesee_event_timestamps_u32`).
  Its feature distance is fdist 0.096 / 0.102, below the 0.15 feature
  threshold. It is not a clone on compression: d_bf 0.15 / 0.19 (threshold
  0.05) and c_top3 0.18 / 0.19 (threshold 0.10). Next is
  `falcon4i_eer_event_index_u32` (fdist 0.26). Own best ratio is 6.55, top
  op `zl.delta_int`, gap −0.14%. The family is structurally the same kind of
  data as other sorted event-time streams (delta-coded monotone ticks).
- Labs are unevenly represented (cortexlab 7, six labs with 1).

## Files

- `discover.sh`, `scripts/select_insertions.py`: one-shot listing and selection
- `sources.tsv`: pinned insertions (spikes.samples, pykilosort log and .ap.meta key, size, ETag)
- `download.sh`, `build.sh`, `verify.sh`, `scripts/ibl_spikes.py`
