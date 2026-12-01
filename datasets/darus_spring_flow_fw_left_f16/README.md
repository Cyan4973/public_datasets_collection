# darus_spring_flow_fw_left_f16

Ground-truth forward optical-flow fields from the
[Spring benchmark](https://spring-benchmark.org/) (scene flow, optical flow
and stereo), published on DaRUS as
[doi:10.18419/darus-3376](https://darus.uni-stuttgart.de/dataset.xhtml?persistentId=doi:10.18419/darus-3376).
Each sample is one rendered frame of the left camera, stored as native IEEE
binary16 `[2160, 3840, 2]` (row, column, u/v component), 33,177,600 bytes.
The values are the per-pixel displacement in pixels from frame t to frame
t+1. They are rendered with Blender Cycles from the assets of the Blender
Studio open movie *Spring*, at 3840x2160, which is twice the 1920x1080 image
resolution on each axis.

The recipe takes 25 frames: the middle frame of 25 evenly spaced scenes out
of the 37 training scenes. That is 829,440,000 bytes and 414,720,000 values.

## License and attribution

- **Dataset:** CC BY 4.0. The DaRUS dataset API (version 2.0, released
  2023-07-17) declares `license = {name: "CC BY 4.0", uri:
  "http://creativecommons.org/licenses/by/4.0"}` for the dataset.
  `train_flow_FW_left.zip` (datafile 199011) is listed with
  `restricted: false`. `download.sh` re-fetches this JSON and checks it.
- **Credit the Spring benchmark:** Lukas Mehl, Jenny Schmalfuss, Azin Jahedi,
  Yaroslava Nalivayko, Andrés Bruhn, *Spring: A High-Resolution High-Detail
  Dataset and Benchmark for Scene Flow, Optical Flow and Stereo*, CVPR 2023
  (arXiv:2303.01943). Data: doi:10.18419/darus-3376, University of Stuttgart.
- **Credit the source movie:** *Spring* (2019) by Blender Studio / Blender
  Foundation. The Spring site states: "The Spring movie assets by Blender
  Foundation are licensed under CC BY 4.0." `download.sh` re-checks this
  sentence but only warns if it is missing; the dataset license comes from
  DaRUS.

## Acquisition (range requests only)

`train_flow_FW_left.zip` is 47,214,992,751 bytes. It is a zip64 archive with
4963 deflated `.flo5` members across 37 scenes. Every request goes to
`https://darus.uni-stuttgart.de/api/access/datafile/199011` with a `Range`
header and `--location`. DaRUS answers each request with a 303 to a presigned
S3 URL, and the S3 store answers the range with a 206. The presigned URL
expires and refuses HEAD, so it is resolved again on every request and never
stored. `download.sh` runs these steps:

1. Fetch the DaRUS metadata JSON and check the license, the file id, the size
   and the MD5.
2. Fetch the last 128 KiB of the zip. The 206 `Content-Range` total must equal
   the pinned size. Parse the EOCD, the zip64 locator and the zip64 EOCD
   record; they must give the pinned central directory location (offset
   47,214,328,192, 664,461 bytes, 4963 entries).
3. Fetch the central directory and check it against its pinned sha256.
   `scripts/selection.py` then re-derives the selection from it, and the
   result must equal `sources.tsv` exactly.
4. For each scene, fetch the local header, 1 KiB of slack and the compressed
   member. The data offset comes from the local header's own name and
   extra-field lengths. The member is raw-inflated (`wbits=-15`). The
   inflated size and CRC-32 must match `sources.tsv`, and the HDF5 must fully
   decode to `flow` = float16[2160, 3840, 2] with 512 chunks.
5. Keep the inflated `.flo5` (3.0 to 17.6 MB) and a JSON sidecar with the
   sha256.

About 245 MB is transferred and 245.5 MB is kept. `discover.sh` regenerates
`sources.tsv` and prints the pins.

## Selection

- All 4963 members must match the name pattern
  `spring/train/<SSSS>/flow_FW_left/flow_FW_left_<NNNN>.flo5`, and every
  scene's frame ids must be contiguous.
- The 37 scenes are sorted, and the scene at index `k*37//25` is taken for
  k = 0..24.
- The frame is the middle one: element `len//2` of the scene's sorted frame
  ids. Scenes have 12 to 307 frames.
- No backward flow, right-camera flow, disparity (`.dsp5`) or image files are
  used. Each of those would be a separate family.

The 25-scene cap comes from the 1 GB output limit. All 37 scenes would be
1.23 GB. Frames are not tiled.

## Decode

`scripts/spring_h5.py` is copied from the accepted
`apple_hypersim_normal_cam_f16` reader, `hypersim_h5.py`. That reader already
validates IEEE binary16 and assembles chunks for any rank. The only change
is the default dataset name. The screener suggested relaxing the f32-only
validator of the dandi_001076 `nwb_hdf5.py` instead. The Hypersim reader
handles the same layout (superblock v0, v1 object headers, layout v3, v1
chunk B-tree) and already had a binary16 validator and a self-test, so it was
reused. The real files have:

- one root link, `flow`;
- dataspace (2160, 3840, 2);
- datatype class 1, size 2, exponent of 5 bits at bit 10, mantissa of 10
  bits, bias 15;
- deflate level 5 and no shuffle;
- chunks of 135x240x1, so each chunk holds one component of a tile, and
  512 chunks in total.

The full chunk grid is required. The u and v components stay interleaved as
stored.

`scripts/selftest.py` runs at the start of `build.sh` and checks these cases
on synthetic files:

- Spring-like rank-3 HDF5 files. They cover:
  - chunks stored out of order;
  - edge chunks;
  - chunks that hold both components;
  - multi-level B-trees;
  - continuation messages;
  - shuffle;
  - filter masks.
- Rejection of fletcher32, big-endian data, integer types, missing chunks and
  a wrong dataset name.
- Deflated zips, plain and zip64-EOCD, including:
  - a local extra field longer than the central-directory extra, with zip64
    local sizes;
  - a data-descriptor member;
  - rejection of renamed, corrupted, wrong-CRC, wrong-size and stored
    members.
- The binary16 statistics, compared against `struct` `'e'` for all 65,536
  words.

While authoring, one real member (scene 0012, frame 0133) was range-fetched
and decoded. It gave 16,588,800 values, no NaN, a range of -13.23 to 20.81 px
and 8,601 distinct words. Neighbour differences across chunk seams were
comparable to those inside chunks (ratio 1.38). Deliberately misplaced chunks
give a ratio of about 68.

## Values and missing-value policy

Words are emitted bit-exact, with no clipping, rounding or NaN replacement.
Undefined-flow pixels are NaN; the scout measured about 0.03% in another
frame. They are kept and counted per sample and per component.
min/max are computed only over finite stored binary16 values, and `verify.py`
uses the same rule. Build and verify fail on any of the following:

- a member that does not match its pins or does not decode;
- more than 5% non-finite values in a frame;
- a finite magnitude above 8192 px.

A frame is dropped and recorded in `filtered/<id>/build_stats.json` when one
16-bit word covers more than 90% of it or it has fewer than 256 distinct
words. Frames whose most common word covers more than 50% are listed there
but kept.

## Verify

`verify.py`:

- re-derives the selection from the downloaded central directory;
- re-checks the identity of each member (size, CRC-32, sha256);
- re-decodes every member and requires the result to be byte-identical to
  the sample;
- recomputes every index statistic with an independent bit-level binary16
  decoder;
- re-applies the policy and checks that the drop set equals the one in
  `build_stats.json`;
- runs a chunk-seam check that does not depend on the HDF5 reader. Across
  all samples, mean |difference| across seams divided by mean |difference|
  inside chunks must be at most 5;
- checks the index fields, duplicates, stray files, constant samples, the
  floors, the 1 GB cap and the manifest's sample count and total size.
