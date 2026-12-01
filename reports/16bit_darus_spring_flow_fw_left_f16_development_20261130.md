# Spring benchmark forward optical flow (left camera) float16 development

## Outcome

Accepted `darus_spring_flow_fw_left_f16`. It holds the ground-truth forward optical flow of the Spring scene-flow / optical-flow / stereo benchmark (Mehl et al., CVPR 2023). The flow was rendered with Blender Cycles from the Blender Studio open movie *Spring* and is published on DaRUS as doi:10.18419/darus-3376.

This is the corpus's first dense optical-flow family at 16 bits. Dense optical flow already exists at 32 bits (`tartanair_optical_flow_f32`, a simulator) and dense PIV at 64 bits (`zenodo_morphodunes_piv_f64`). A 16-bit dense velocity field also exists (`itslive_landsat8_greenland_velocity_pair_vxvy_i16`, glacier m/yr int16). The novelty is therefore new content in a known modality, from a new source. It is not a new modality and not a width variant of an ingested file.

## Source and rights

- Source: DaRUS `train_flow_FW_left.zip`, datafile 199011, 47,214,992,751 bytes, MD5 `5cf887fa4b2003909db31336ab917664`. It is a zip64 archive with 4,963 deflated `.flo5` members over 37 training scenes.
- Central directory: 664,461 bytes at offset 47,214,328,192, sha256 `34b766317004eb081f56a65f5c08cb37df2482e39697a89bfecd723f1238f35c`.
- Access: anonymous HTTP range GETs through `https://darus.uni-stuttgart.de/api/access/datafile/199011`. Each request is answered with a 303 to a presigned S3 URL, which is re-resolved every time. The archive is never fetched whole. The range requests total about 244 MB.
- License: CC BY 4.0. The DaRUS dataset API (version 2.0, released 2023-07-17) declares `license = {name: "CC BY 4.0", uri: "http://creativecommons.org/licenses/by/4.0"}` at dataset level and sets no termsOfUse or termsOfAccess. File 199011 has `restricted: false`. download.sh re-checks the license, file id, size and MD5 on every run. spring-benchmark.org states that the Spring movie assets by Blender Foundation are licensed under CC BY 4.0.
- Attribution: Mehl, Schmalfuss, Jahedi, Nalivayko, Bruhn (Spring, CVPR 2023, DaRUS) and Blender Studio / Blender Foundation (*Spring*, 2019).

## Shape and conversion

Each natural record is one `.flo5` member: the forward flow of one frame of one scene. The member is an HDF5 file holding a single dataset, `flow`:

- float16 [2160, 3840, 2], i.e. 2x the 1920x1080 image resolution on each axis;
- IEEE binary16 (class 1, size 2, 5-bit exponent at bit 10, 10-bit mantissa);
- deflate level 5;
- 512 chunks of 135x240x1 in a v1 chunk B-tree.

The recipe:

1. raw-inflates each member (wbits -15) and checks its CRC-32 and size against the pins;
2. decodes it with a pure-stdlib HDF5 reader, copied from the accepted `apple_hypersim_normal_cam_f16` reader, where only the default dataset name differs;
3. writes the 16,588,800 binary16 words unchanged in C order (row, column, u/v interleaved as stored), including NaN.

Selection is deterministic and is re-derived from the pinned central directory. The 37 scenes are sorted, the scene at index k*37//25 is taken for k = 0..24, and the middle frame (`len//2`) of each is used. The 25-scene cap comes from the 1 GB output cap; 37 frames would be 1.23 GB. Frames are not tiled.

Missing-value policy:

- NaN and Inf are kept bit-exact and counted. Min and max are computed over finite stored values only.
- Build and verify fail on more than 5% non-finite values or any finite |value| above 8192.
- A frame is dropped if one word covers more than 90% of it or it has fewer than 256 distinct words.

## Accepted output

- Primary samples: 25, each 33,177,600 bytes and 16,588,800 values.
- Primary values: 414,720,000.
- Primary bytes: 829,440,000.
- Retained member bytes (inflated .flo5): 245,498,280. Wire bytes for the members: 244,221,916.
- NaN: 6,376 values (fraction 1.537e-5) in 10 of the 25 frames. Inf: 0.
- Finite range: -107.5 to 227.5 px. Per-frame ranges run from -0.96..-0.04 (scene 0007) to -107.5..136.9 (scene 0030).
- Distinct words per frame: 3,834 to 40,224.
- Dropped as degenerate: 0.
- Flagged for top-word share above 0.5, and kept:
  - scene 0036: 0x0000 covers 85.3%;
  - scene 0015: 0x0000 covers 59.7%.

  In both, the zeros are static background under a static camera.
- zlsim breadth: OK. The nearest family is downstream `susy_axial_met`, at distance 0.057 and loss 0.007.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/darus_spring_flow_fw_left_f16` passed with no warnings.
- **verify.sh:** ran it myself and it exited 0.
  - The selection re-derives from the central directory.
  - All 25 samples are byte-identical to a fresh decode.
  - The statistics recomputed with the bit-level half decoder match the index.
  - The drop set is empty.
  - The chunk-seam ratio is 0.916; the limit is 5.
- **Build stays local:** build.sh and verify.sh read only `.data/downloads`. No network calls appear in the build or verify path.
- **Reader provenance:** diffed `spring_h5.py` against the accepted `hypersim_h5.py`. Only the docstring and the default dataset name differ.
- **Separate decode path:** I wrote my own B-tree walker. It scans `TREE` nodes, reads chunk keys and addresses, zlib-inflates each chunk and compares it with the sample at its (row, column, component) offset. On members 0041 and 0036 it found 512 of 512 chunks, 512 distinct offsets and 0 mismatched values.
- **Byte inspection** (stdlib `array`/`struct`, scenes 0041, 0030, 0007 and 0001):
  - Exponent fields fall at 10-22, which means 2^-5 to 2^7 px under IEEE half. Together with the validated HDF5 datatype message, this confirms `float_format = ieee754` and rules out bfloat16.
  - Neighbour differences are 0.0005-0.04 px horizontally and vertically, against 0.23-20 px between u and v at the same pixel. So the interleave and the 3840-pixel row width are correct.
  - Scene 0041's 227.5 px maximum sits in a coherent region of 34,614 v values above 50 px, not isolated spikes.
- **Fill:** a tile map of exact (u, v) = 0 in scenes 0036 and 0015 shows coherent static regions around moving foreground. Pixels where only u or only v is zero are rare. This is genuine zero flow, not a fill or no-data artifact.
- **Rights:** I read the saved DaRUS JSON. The license is dataset-level CC BY 4.0, termsOfUse and termsOfAccess are null, and file 199011 has `restricted: False`. The saved spring-benchmark.org HTML contains the Blender CC BY 4.0 sentence, split by an `<a>` tag. download.sh's single-line grep therefore prints a false "not found" warning; this is cosmetic and non-fatal. No credentials appear in any script.
- **Novelty:** `novelty.py` with `--url` (datafile 199011, darus-3376, spring-benchmark.org) and terms (spring, optical flow, flo5, scene flow) found no matches for this source. `--type dense_vector_field` lists only TartanAir (32-bit) and MorphoDunes PIV (64-bit). `--vocabulary` shows the 16-bit glacier vx/vy int16 family, a different quantity and process.
- **Note for a future touch-up (not blocking):**
  - The manifest says displacement "in pixels" without naming the pixel grid. Under Spring's evaluation protocol, the super-resolved ground truth is compared against full-HD estimates, which suggests full-HD pixel units. I did not verify this from primary documentation.
  - The download.sh license grep could be made tag-tolerant.
