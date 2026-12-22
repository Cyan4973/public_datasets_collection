# DANDI:000559 MoSeq open-field mouse depth video (uint8, mm)

The moseq2-extract processed depth video from the Datta lab dataset
"Spontaneous behaviour is structured by reinforcement without explicit reward"
(Markowitz et al., Nature 2023;
[DANDI:000559 v0.261113.1911](https://dandiarchive.org/dandiset/000559/0.261113.1911),
CC BY 4.0, DOI 10.48324/dandi.000559/0.261113.1911). Each pixel holds the height
in millimetres of a freely moving mouse above the open-field floor, in an 80x80
px crop centred on the mouse and rotated to its heading. Each sample is the first
3,000 frames (100.0 s at 30 fps) of one session, stored as native uint8 in
frame-major `[3000, 80, 80]` order.

## Material

- Source field: `/processing/behavior/moseq_extract_group/processed_depth_video/data`,
  an `ndx-depth-moseq` `DepthImageSeries`. Its description reads "3D array of depth
  frames (nframes x w x h, in mm)", with unit `millimeters`, conversion 1.0 and
  offset 0.0. It is stored as `H5T_STD_U8LE [T, 80, 80]` in `[chunk_t, 5, 5]`
  chunks with deflate level 4 and no shuffle.
- Generation: a top-down depth camera at 30 fps, then moseq2-extract (floor
  subtraction, mouse segmentation, cable and tail filtering, crop centred on
  the mouse and rotated to its heading). The file's own
  `MoSeqExtractParameterGroup` documents the settings. Every kept file must
  carry exactly `crop_size_height = crop_size_width = 80`, `max_height = 100`,
  `min_height = 10`, `fps = 30` and `frame_dtype = 'uint8'`. `meta-plan`
  re-checks these on each run.
- Regime: 0 means floor or a pixel outside the mouse. The body is a smooth
  integer height field: modes around 30-40 mm, rearing up to the 100 mm clip.
  In the real-data preview of two sessions (sub-10 reinforcement, sub-5891
  velocity-modulation), frames were spatially coherent with no tile seams,
  101 distinct values, max 100, and 86-90% exact zeros. That sparse ring is
  the regime itself, so expect the gate's fill warning (one value ≥ 80%).
- The camera-to-floor distance (`distant_depth`, 689-708 mm) differs per rig. It
  only affects the background subtraction upstream; the emitted quantity is
  always floor-referenced height in mm. It is recorded per sample in the index.

## Scope (bounded subset: one session per mouse)

The dandiset has 1,942 NWB files (1,934 behaviour sessions, 63 behavioural
mice, 10.1 GB for the 36 pinned files alone) plus 2,483 AVI files. A whole
session is 53,552-134,333 frames (345-860 MB raw), too large for one family.
The fixed, content-blind rule (`scripts/discover.py`) is:

| family | subjects available | rule | kept |
|---|---|---|---|
| velocity-modulation | 9 | all (their velocity-modulation sessions) | 9 |
| reinforcement-photometry | 8 | all | 8 |
| reinforcement | 28 (excluding the 5 dls-ai32jr mice used above) | every 3rd in sorted-id order | 10 |
| photometry | 18 | every 2nd in sorted-id order | 9 |

For each chosen mouse, the recipe takes the first session of that family in
asset-path order whose layout passes every pin. All 36 first candidates passed,
so none were skipped. Each sample covers frames 0-2999 of the session. Not
collected: other sessions, the rest of each session, `loglikelihood_video`,
background and ROI images, scalar kinematics, photometry and optogenetics
series, the AVI videos, and the 8 ophys-only or keypoint `image+ophys` files.

### Deviation from the screener's sketch (please review)

The screener proposed taking each file's first full `[3376, 5, 5]` time-chunk
row (frames 0-3375) and skipping files chunked any other way. Discovery showed
that the time-chunk length is not a dataset constant. It is h5py's per-file
auto-chunk length (about ceil(T/16)): 3,347-5,058 frames across the selected
files. Only 3 of the 36 selected sessions have `chunk_t = 3376`. Applying the rule
strictly would mean probing hundreds of further files and choosing sessions by
their exact length (54,001-54,016 frames). That is a storage artefact, not a
property of the material. Instead, the recipe
fixes the sample at the first 3,000 frames, which one chunk row covers in every
selected file. It fetches only the chunks that intersect frames 0-2999 and
drops frames ≥ 3000 of those chunks. The 5x5 spatial tiling is still pinned,
and nothing is re-gridded or resampled. The code also handles a prefix that
spans several chunk rows (the self-test exercises this), but no selected file
needs it.

Realized output (build 2026-12-22): 36 samples × 19,200,000 values =
691,200,000 bytes, 0 sessions dropped, 9/8/10/9 sessions per family. Every
sample has max 100 and 100-101 distinct values. Exact-zero fraction per sample
is 0.828-0.901 (0.865 overall). Download: 593 metadata blocks (38,862,848
bytes), 45 byte spans (96,716,757 bytes, of which 92,529,735 bytes are chunk
payload) and about 0.15 MB of JSON. The driver measured 136,999,509 bytes on
disk.

Gate: PASS. Strict v2 (`tools/autocollect/strict_v2.py gate`): verdict OK,
no clone and no sibling. Nearest neighbour is `household_power_uci:power_kitchen`
at fdist 0.23 (threshold 0.15). best_bf is 10.83 (top op `zl.sparse_num`),
gap_pct 3.1. One fill warning (mode share 0.91, the zero ring around the mouse).

## Pipeline

1. `download.sh` runs the synthetic self-test. It then fetches and checks the
   live version JSON (license `spdx:CC-BY-4.0`, `dandi:OpenAccess`, 4,425 files)
   and each pinned asset's version-scoped JSON (path, size, dandi-etag,
   sha2-256, blob URL).
2. It range-fetches the pinned 64 KiB HDF5 metadata blocks. `meta-plan` walks
   superblock → `/identifier` → `parameters` → `processed_depth_video/data`.
   It then does a pruned walk of the v1 chunk B-tree, visiting only children
   whose key's time offset is below 3000, and asks for any block still missing.
3. `meta-plan` requires the 256 prefix chunk addresses to equal `chunks.tsv`.
   It coalesces them into spans (gaps ≤ 256 KiB are bridged) and writes
   `span_ranges.tsv`. Every range must return 206 with the exact
   `Content-Range` and the pinned ETag.
4. `inventory` cuts each chunk out of its span and inflates it to exactly
   `chunk_t*25` bytes. It rejects values above 100 or an all-zero prefix, and
   records per-chunk SHA-256.
5. `build.sh` re-runs `meta-plan` and `inventory` offline. It reassembles the
   tiles with strided copies (element `[t, i, j]` of tile `(t0, y0, x0)` goes to
   `[t0+t, y0+i, x0+j]`), applies the drop rule (≥ 1% nonzero, ≥ 20 distinct
   values), and writes `samples/<id>/moseq_processed_depth_mm_u8/<family>_sub-<subject>_<asset8>.u8`
   plus `index/<id>/samples.jsonl`. Each index row carries the shape, family,
   subject, NWB identifier, session frames, chunk_t, distant_depth, zero count,
   distinct values, min/max and sha256.
6. `verify.sh` re-cuts and re-inflates every chunk with plain `zlib`. It
   re-assembles frames with an independent per-frame loop, byte-compares each
   sample, and checks every index field, the drop split, duplicates, stray
   files, coverage of all four families and the manifest totals.

Files: `sessions.tsv` and `chunks.tsv` (pins, from `scripts/discover.py`);
`scripts/nwb_hdf5.py` (verbatim reader from the accepted DANDI recipes);
`scripts/moseq_depth.py`; `scripts/verify_depth.py`; `scripts/selftest.py`;
`scripts/range_lib.sh`.

## Notes for review

- Novelty: no local or registry recipe covers MoSeq, DANDI:000559, depth-camera
  behaviour or rodent depth crops. The nearest 8-bit material is grayscale
  microscopy or camera frames, and segmentation or label rasters. The existing
  depth maps (TUM RGB-D, BOP) are 16-bit raw sensor depth in scene coordinates,
  not floor-referenced, object-centred mm heights.
- Bounded prefix: each sample is one session's first 100 s, not a tile or shard.
  Sessions are never concatenated.
- Syllable labels (`BehavioralSyllableOffline`, a u8 categorical AR-HMM state
  per frame) were deliberately left out. They are a different kind of quantity,
  and the family should stay one coherent depth-height material.
