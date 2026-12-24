# gQIR real colour-SPAD binary photon frames uint8 development

## Outcome

Accepted `hf_ary4n_ubicept_spad1024_color_binary_photon_frames_u8`. Each sample is one complete native binary single-photon frame from a 1-megapixel colour SPAD camera, the Ubicept SPAD1024S prototype. The camera writes each frame as uint8 0/1 values. These frames come from the gQIR real-capture dataset (Garg, Ma, Gupta; CVPR 2026).

There was no SPAD or quanta-image-sensor binary-frame family in the local or downstream corpus. Event-counting detector rasters already exist at 8 bits:
- `empiar_10511_k2_counting_movie_frames_u8` (Poisson electron counts)
- `dandi_001337_zebrafish_hindbrain_2p_photon_counts_u8`
- `nasa_pds_msl_chemin_eda_xrd_photon_count_maps_u8`

This recipe is therefore a new source and instrument with a strictly 1-bit detection quantity, not a new modality.

## Source and rights

- Source: Hugging Face dataset `aRy4n/real-color-SPAD-indoor6`, pinned at commit `898c3d3d4fe831eb092a4ff9ae5b327d3e0a3e62`.
- Files: six scene HDF5 photon cubes, 12.4-15.9 GB each. Each is identified by its LFS sha256 (`X-Linked-ETag`), `X-Linked-Size` and `X-Repo-Commit`, checked before every walk.
- The six scenes are christmasLights0003, compositeScene0001, dieDrop0001, dieDrop0002, helmet0001 and helmet0002.
- The root-level `data.ubi.h5` has the same LFS sha256 as helmet0001 and is excluded.
- Six `report_graph_config.json` files are pinned by size and sha256.
- License: CC BY 4.0. The dataset card YAML at the pinned revision reads `license: cc-by-4.0`, the HF API tags the repo `license:cc-by-4.0`, and the repo is public and ungated. Attribution goes to the gQIR paper (arXiv:2602.20417) and the dataset URL.
- Safety: the scenes show tabletop objects (helmet and gloves, dice, Christmas lights and vase, a composite still life). The only human element is an unidentifiable moving hand in dieDrop0001.

## Shape and conversion

- Natural record: one HDF5 chunk dataset `/capture_integrated/raw_hdf5/<6-digit id>` = one binary exposure. Its metadata reads FramesChunkUInt8, 1024x1024x1x1, contiguous layout, no filter pipeline, `num_integrated_binary_frames` 1 and cfa BGGR.
- Fetching: download.sh never downloads the files whole. It walks the HDF5 superblock v0, v1 B-tree, SNOD nodes and local heap using curl range requests and a pure-stdlib parser (`scripts/spad_h5.py`), which is self-tested on a synthetic HDF5 file.
- Selection: content-blind sorted positions `floor((2j+1)*M/100)`, j = 0..49, per scene. Frames flagged `frame_dropped` (zero-filled) or all-zero would be skipped; 0 were skipped.
- Validation: each 1 MiB block must contain only bytes in {0,1} and is pinned by sha256.
- Output: each frame is emitted unchanged as one uint8 sample, row-major 1024 x 1024. The BGGR mosaic is kept as the native single-channel sensor raster, as in the accepted `google_hdrplus_pixel_raw_bayer_u16`.
- Capture configuration, checked in all scenes: 4000 binary fps, 1000 ns exposure, 1 binary frame per chunk, 1024x1024 ROI, ChunkWriteHDF5 compression_level 0.

## Accepted output

| scene | chunks in file | frames | p(1) mean | p(1) min | p(1) max |
|---|---|---|---|---|---|
| christmasLights0003 | 14,584 | 50 | 0.0614 | 0.0426 | 0.0705 |
| compositeScene0001 | 14,272 | 50 | 0.2861 | 0.1841 | 0.4056 |
| dieDrop0001 | 14,594 | 50 | 0.2773 | 0.2550 | 0.3153 |
| dieDrop0002 | 14,190 | 50 | 0.2276 | 0.2101 | 0.2433 |
| helmet0001 | 15,069 | 50 | 0.3008 | 0.1868 | 0.3674 |
| helmet0002 | 11,761 | 50 | 0.2243 | 0.2165 | 0.2315 |

- Primary series: `spad_photon_detection_u8` (uint8, native_numeric)
- Primary samples: 300
- Primary values / bytes: 314,572,800 / 314,572,800
- Sample size: 1,048,576 values each (median 1,048,576)
- Ones: 72,219,737 (mean p(1) 0.2296, zero share 0.7704)
- Aggregate SHA-256 over samples sorted by path: `763a116cd50afb6d27acec3934dab78e6dcfd644c18c2377e49992580ac1a1b8`
- Download: about 391 MB of range reads (300 MiB of frames plus about 13 MB of HDF5 metadata per file) out of an 83 GB source.
- Strict v2: OK. Nearest `tr_train:h1_trelem._0` at fdist 0.128, d_bf 0.44, c_top3 0.44. best_bf 10.49, top op `zl.sparse_num`, gap -0.09%. No redundant series, sibling clones or interleave warnings.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, run by the judge: the self-test passes, and all 300 samples match their downloaded frames byte for byte. The domain, duplicate, non-row-repeat, per-scene count and manifest total checks all pass.
- Independent decode check: I range-fetched 4 KiB at the recorded object-header address of helmet0001 chunk 000150. The header is version 1, and bytes header+2048 onward equal the stored sample's first 2048 bytes exactly.
- Byte statistics (stdlib Python):
  - The CFA modulation is real and aligned: the (0,0) B sublattice fires at about 1/3-1/2 the G/R rate.
  - Per-pixel 50-frame count variance is 3.3-7.3x the uniform-binomial variance.
  - The count maps have same-colour lag-2 correlation of 0.11-0.71.
  - Rendered 50-frame sums show the real scenes.
  - No pixel fires in all 50 frames, so there are no stuck pixels.
  - Single frames are near-Bernoulli (spatial context cuts entropy only about 10%). That is inherent to 1-bit photon detection.
- Fill warning: justified. Zeros are genuine no-photon outcomes; the zero share is 0.77 overall and 0.94 in the dim christmasLights scene. Camera zero-filled dropped frames are excluded by design.
- Width: the 1-bit values are stored as uint8 by the camera software itself (FramesChunkUInt8). This is the native source width, and binary u8 precedent exists (DOROTHEA).
- Rights: the HF API and README at the pinned sha confirm cc-by-4.0, ungated. No credentials appear in any script, and build.sh is local-only.
- Novelty: `novelty.py` (`--url`, `--terms`, `--type/--instrument/--archive`, `--vocabulary`) found no prior SPAD binary-frame family. I ran it through a /tmp wrapper because an existing corpus URL raises `ValueError: Invalid IPv6 URL` in `normalize_url`, which is a tool bug unrelated to this recipe.
- Minor doc note: the README's "about 1 MB of HDF5 metadata reads per file" understates the realized figure of about 13 MB per file. This does not affect output or scope.
