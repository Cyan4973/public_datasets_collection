# gQIR real colour SPAD captures: native 1-bit photon-detection frames (uint8 0/1)

Source: Hugging Face dataset [`aRy4n/real-color-SPAD-indoor6`](https://huggingface.co/datasets/aRy4n/real-color-SPAD-indoor6),
pinned at commit `898c3d3d4fe831eb092a4ff9ae5b327d3e0a3e62`. Captures by Garg, Ma and Gupta (UW-Madison WISION Lab) for
*gQIR: Generative Quanta Image Reconstruction* (CVPR 2026, arXiv:2602.20417), taken with a prototype Ubicept SPAD1024S
1-megapixel colour SPAD camera (sensor serials 2221001125 / 23430017Q4 in every chunk's metadata).

License: CC BY 4.0. The dataset card YAML says `license: cc-by-4.0`, and the HF API tags the repo `license:cc-by-4.0`
(public, not gated). Attribution is required: cite the gQIR paper and the dataset URL.

## What is collected

- One series, `spad_photon_detection_u8`, with 300 samples. Each sample is one complete binary SPAD frame: 1024 x 1024 uint8
  values, 1,048,576 bytes, row-major as stored. The values are 0 or 1. A 1 means the pixel's single-photon avalanche
  diode fired at least once during the single 1 us binary exposure (the frame rate is 4,000 binary frames/s).
- The BGGR colour filter array is kept as stored, in one series. The CFA mosaic is part of the native sensor raster.
  Splitting it into four sub-lattices would be a local re-layout, not a source variable.
- The 6 scenes are christmasLights0003, compositeScene0001, dieDrop0001, dieDrop0002, helmet0001 and helmet0002, with
  50 frames each. The root-level `data.ubi.h5` has the same LFS sha256 as `helmet0001/data.ubi.h5`, so it is excluded.
- Homogeneity: one camera and one capture configuration. download.sh checks this in all 6 `report_graph_config.json`
  files: 4000 fps, `exposure_length_ns` 1000, `num_integrated_binary_frames` 1, ROI 1024x1024, ChunkWriteHDF5
  `compression_level` 0. Every chunk's metadata must also read `FramesChunkUInt8`, 1024x1024x1x1, BGGR and 1 integrated
  frame. Only the detection probability changes, with scene illumination.

Per-scene detection probability p(1) over the 50 collected frames, from the realized build
(`filtered/<id>/ingest_stats.json`, re-derived by verify.sh). No frames were skipped as dropped or all-zero.

| scene | chunks in file | p(1) mean | p(1) min | p(1) max |
|---|---|---|---|---|
| christmasLights0003 | 14,584 | 0.0614 | 0.0426 | 0.0705 |
| compositeScene0001 | 14,272 | 0.2861 | 0.1841 | 0.4056 |
| dieDrop0001 | 14,594 | 0.2773 | 0.2550 | 0.3153 |
| dieDrop0002 | 14,190 | 0.2276 | 0.2101 | 0.2433 |
| helmet0001 | 15,069 | 0.3008 | 0.1868 | 0.3674 |
| helmet0002 | 11,761 | 0.2243 | 0.2165 | 0.2315 |

## How it is fetched (download.sh)

The HDF5 files are 12.4-15.9 GB each and are **never downloaded whole**. All network I/O goes through the `curl`
binary. `scripts/fetch_frames.py` calls curl as a subprocess for range requests and parses the bytes in pure-stdlib
Python (`scripts/spad_h5.py`):

1. HEAD the pinned `resolve/<rev>/<scene>/data.ubi.h5` URL. Require `X-Repo-Commit` to equal the pinned commit,
   `X-Linked-Size` the pinned size and `X-Linked-ETag` the pinned LFS sha256. Then use the CDN redirect for range reads.
2. Walk superblock v0, then the root group, `/capture_integrated`, and `/capture_integrated/raw_hdf5`. These are
   old-style groups: symbol-table message, v1 B-tree, SNOD and local heap. Collect the 6-digit chunk names from the
   group's local heap and sort them. Chunk ids have gaps where the camera stream skipped chunks, so selection works by
   position in the sorted list, not by id.
3. Use the evenly spaced, content-blind target position `floor((2j+1)*M/100)` for j = 0..49. Descend the B-tree to that
   name and read the object header: contiguous data-layout message plus the JSON `metadata` attribute. Validate the
   structure. If `frame_dropped` is true (zero-filled placeholder) or the pixels are all zero, move to the next sorted
   chunk, at most 8 steps.
4. Fetch the 1 MiB contiguous data block. Require every byte to be in {0,1}. Store it as
   `downloads/<id>/frames/<scene>/<chunk>.u8` and add a record (positions, addresses, sha256, ones, timestamp, skips)
   to `frames.jsonl`.

Re-runs resume and skip frames that are already present and match their sha256. Expected download size is about
315 MB (300 x 1 MiB, plus about 1 MB of HDF5 metadata reads per file, which are not stored). The pre-check took about
5 s per frame, so a full run takes roughly 30 minutes.

`scripts/selftest.py` writes a synthetic HDF5 file by hand. It has superblock v0, a 3-level v1 B-tree with K=2,
SNODs, local heaps, a continuation message, fixed-string and variable-length (GCOL) attributes, and gapped chunk ids
including dropped and all-zero frames. The test checks enumeration, B-tree descent, metadata decoding and the
selection and skip logic. download.sh and verify.sh both run it first.

## Build and verify

- `build.sh` re-checks each downloaded frame: the even-spacing formula, size, sha256, {0,1} domain, non-constant and
  no duplicates. It writes `samples/<id>/spad_photon_detection_u8/<scene>__chunk<id>.bin` unchanged, plus
  `index/<id>/samples.jsonl` (standard fields plus scene, chunk id, camera timestamp, p1, sha256).
- `verify.sh` re-derives the expected sample set from the download records, compares every sample byte-for-byte with
  its source frame, checks the index fields, the value domain, non-constant and non-row-repeating frames, duplicates,
  50 frames per scene with plausible p(1), and the manifest totals (300 samples, 314,572,800 bytes).

## Strict v2 pre-check (author phase)

The screener asked for this before the full build. `tools/autocollect/strict_v2.py gate` was run on the 12 pre-check
frames (2 per scene) through a throwaway recipe in `/tmp`. Verdict: **OK**, not redundant. The nearest family is
`tr_train:h1_trelem._0` with fdist 0.127 but d_bf 0.44 and c_top3 0.44, so it is not a clone. Next come
`h1_L5class` (fdist 0.17), `cms_LHE_Nglu` (0.23) and Binance `buyer_maker_u8` (0.23, d_bf 0.11). best_bf 10.5x, top
op `zl.sparse_num`, production gap +0.3%. There is one fill warning: mode share 0.91, because zeros dominate,
especially in the dim christmasLights scene. That is inherent to photon-starved binary frames.

## Caveats

- Each frame is close to independent Bernoulli noise around the scene's irradiance, plus fixed-pattern hot pixels and
  the CFA. Most of the compressible structure is the low p(1) and the 2x2 CFA modulation.
- Each file holds about 5 s of capture (about 20,000 chunk ids at 4 kfps). The 50 frames per scene are about 0.1 s apart, so they are distinct photon realisations of mostly static
  scenes (the dieDrop scenes include motion).
