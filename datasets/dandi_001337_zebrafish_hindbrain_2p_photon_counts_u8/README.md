# DANDI:001337 larval zebrafish hindbrain raw two-photon photon counts (uint8)

The raw two-photon calcium-imaging movies of the dataset "Fixed hot/cold stim
medulla" (Balakrishnan & Haesemeyer, Ohio State, 2025;
[DANDI:001337 v0.250814.1917](https://dandiarchive.org/dandiset/001337/0.250814.1917),
CC BY 4.0, DOI 10.48324/dandi.001337/0.250814.1917). Each pixel of each frame
holds the number of photons counted by the photon-counting detector of the
Haesemeyer lab's custom two-photon microscope while it scans one 512x512 Z
plane of the larval zebrafish hindbrain. Each sample is the first HDF5
time-chunk row (frames 0-160, 67.5 s at 2.3866 Hz) of one imaging-plane file,
stored as native uint8 in frame-major `[161, 512, 512]` order (42,205,184
bytes).

## Material

- Source field: `/acquisition/<plane name>.tif/data`, an NWB core
  `TwoPhotonSeries` described "Raw acquisition photon counts", with unit
  `Photon count`, conversion 1.0 and offset 0.0. It is stored as
  `H5T_STD_U8LE [2576, 512, 512]` in `[161, 32, 32]` chunks with deflate
  level 4 and no shuffle, and `starting_time.rate` = 2.3866348448687353 Hz.
- Context, pinned for every file: exactly one device `OSU_2P_1`
  ("OSU Haesemeyer Lab, 2-Photon 1") and one imaging plane with location
  `Medulla`. The indicator is `H2B:GCaMP6s` and the subject genotype is
  `nac -/-; Elavl3-H2B:GCaMP6s` in all 20 selected files, including the fish
  whose names carry a "vglut" tag. Larvae are 5-7 dpf, under a hot/cold
  water-flow temperature-stimulus protocol (`FlowExperiment-warner-temp-stim`).
- Regime: photon counts are small integers. Most pixel dwells see no photon,
  so 0 dominates. Labelled nuclei and neuropil show up as low-count clusters,
  typically 1-10 and up to about 20. In the author-time probes:
  - The real-data test of the sparsest selected file (240814-Fish73, plane 14)
    gave 97.9% zeros, 9 distinct values and a max of 11.
  - The scout's block from Fish62 plane 1 (not selected) was about 89.8% zeros
    with a max of 20.
  - Centre tiles of the other selected files range from 38% to 96% zeros.

  The zeros are genuine photon-count zeros, not padding, so expect the gate's
  fill warning (one value ≥ 80%).
- The reassembled real frames show no tile seams. In the time-summed image of
  the test file, the mean absolute difference between adjacent columns or rows
  across 32-pixel tile boundaries (1.92 / 1.89) equals the difference inside
  tiles (1.87 / 1.89).

## Scope (bounded subset)

The dandiset has 223 NWB files (28.8 GB compressed): 13 fish, 10-20 Z planes
each, one plane per file. A whole plane recording is 2,576 frames, 675 MB raw.
The fixed, content-blind rule (`scripts/discover.py`) is:

- Sort the 223 asset paths and take the 20 files at sorted positions
  `(2i+1)*223//40`, i = 0..19. These are the midpoints of 20 equal strata.
- Assert that all 13 fish are covered. They are: 6 fish once and 7 fish twice
  (Fish62, 72, 85, 89, 90, 92, 94).
- Every selected file must pass every structural pin. A failing file is a
  fatal error and is never silently replaced. All 20 passed at author time.
- Take time-chunk row 0, i.e. frames 0-160, exactly one stored chunk row. It
  is cut on the file's own storage boundary, with no partial chunks and no
  scattered windows. 512/32 is exact, so there are no spatial edge tiles.

Realized output: 20 samples x 42,205,184 bytes = 844,103,680 bytes, provided
no file is dropped. The drop rule, shared by build and verify, keeps a file
only if ≥ 1% of its values are nonzero and it holds ≥ 5 distinct values;
dropped files are not replaced. The sparsest file tested passes with 2.1%
nonzero.

Not collected: frames 161-2575, the other 203 plane files, the suite2p
processing outputs, the stimulus series, and the sister dandiset 001339
(trigeminal ganglion, same rig and format). 001339 is deliberately left out
to keep one tissue regime.

## Acquisition path

- `download.sh` does the following:
  1. Runs the synthetic self-test.
  2. Re-checks the live version JSON: license `spdx:CC-BY-4.0`,
     `dandi:OpenAccess`, 223 files.
  3. Re-checks every pinned asset JSON: path, size, dandi-etag, sha2-256 and
     blob URL.
  4. Range-fetches the pinned 64 KiB HDF5 metadata blocks: 205 blocks,
     13.4 MB.
  5. Range-fetches one exact span per file holding its 256 time-row-0 chunks:
     20 spans, 74.6 MB.
  6. Validates the chunks.

  Every 206 response must carry the exact `Content-Range` and the pinned
  ETag. The total is about 88 MB.
- `build.sh` re-walks the HDF5 metadata offline and re-checks every pin
  (`meta-plan`). It then inflates each chunk to exactly 164,864 bytes,
  reassembles the 16x16 tile grid and writes the samples plus
  `index/<id>/samples.jsonl` and `filtered/<id>/build_stats.json`.
- `verify.sh` re-derives every sample independently: plain `zlib.decompress`
  and a different reassembly loop. It then byte-compares the samples and
  checks the index fields, the drop rule, duplicate and constant samples,
  stray files, 13-fish coverage and the manifest totals.
- `scripts/nwb_hdf5.py` is a verbatim copy of the standard-library HDF5
  reader of the accepted DANDI recipes; only its docstring changed.
  `scripts/range_lib.sh` is the shared curl helper. `scripts/selftest.py`
  writes byte-level synthetic NWB-like HDF5 files and checks:
  - the reassembly against a known array whose per-pixel values depend on t,
    y and x
  - MissingBlock reporting
  - multi-span coalescing
  - tamper, truncation and all-zero rejection
  - 13 corrupted-structure cases
- Discovery: the chunk addresses of the first selected file were
  cross-checked against the Neurosift LINDI index, and all 256/256 agree.
  `files.tsv` and `chunks.tsv` hold the pins.

## Novelty

This is a new source and instrument line for the corpus: a native 8-bit
photon-counting two-photon movie. The nearest local recipes are:

- `aind_bci_2p_scanimage_trials_i16`: a two-photon movie, but analog PMT
  int16 codes at 16 bits.
- `dandi_001076_zebrafish_calcium_fluorescence_f32`: ROI traces.
- `dandi_haesemeyer_zebrafish_plaid_fish_heading_f64`: same lab, behaviour.
- `dandi_000559_moseq_processed_depth_video_mm_u8`: a u8 video, but
  depth-camera heights.

The scout's Strict v2 probe on one real block gave verdict OK. The nearest
family was `parsivel_raw_velocity_diameter_counts_u8` at fdist 0.173, with
d_bf 1.85 and c_top3 1.96, so the compression behaviour is far apart.

Builder's author-time preview: `strict_v2.gate_recipe` on the sparsest
selected plane (240814-Fish73 Z14, 97.8% zeros, built in /tmp from one
fetched span) gave verdict OK and redundant=False. Other figures:

- best_bf 53.2 (top op `zl.sparse_num`), production gap 0.0%.
- Nearest family: local `dandi_001201_link_utah_threshold_crossings_u8` at
  fdist 0.180.
- Next nearest: `sentinel2_l2a_scene_classification_u8` at 0.230, and
  `cloudnet_juelich_target_classification_u8` at 0.241, where d_bf is 0.27
  and c_top3 is 1.64.
- The parsivel count families are not among its nearest neighbours.

So the dim end of the range does not collapse onto the parsivel u8 counts,
and the dense end (the scout's block) sits 0.173 from parsivel with
d_bf 1.85. The production gate on all 20 samples runs at build time.

## Deviations from the screener notes (please review)

- **Range source URL.** The screener suggested range GETs through
  `api.dandiarchive.org/.../download/` with `-L`, re-resolving the presigned
  URL each time. The recipe instead range-fetches the stable S3 blob URL
  (`https://dandiarchive.s3.amazonaws.com/blobs/...`) that each asset's own
  version-scoped JSON lists in `contentUrl`, as the accepted
  `dandi_000559_moseq_processed_depth_video_mm_u8` recipe does. Rationale:
  - The presigned redirect target expires, while the blob URL is
    anonymous, stable and supports Range.
  - Identity is enforced more strictly than by re-resolving. `download.sh`
    re-reads the asset JSON on every run and requires the blob URL, size,
    dandi-etag and sha2-256 to equal `files.tsv`. Every 206 response must
    then carry the pinned ETag and the exact `Content-Range START-END/<size>`.
- **Chunk offsets.** These come from the standard-library HDF5 v1 B-tree
  walk, which `meta-plan` re-runs on every download and build. LINDI was used
  only as an author-time cross-check on the first selected file (256/256
  agree).
