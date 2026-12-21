# BOP HomebrewedDB PBR-BlenderProc4BOP rendered depth (uint16, 0.1 mm)

400 native uint16 depth maps (640x480) from the BOP Challenge 2020 synthetic
training renders of HomebrewedDB (`hb_train_pbr.zip`, Hugging Face
`bop-benchmark/hb`). The renders come from BlenderProc4BOP, a physically based
path tracer. The 33 HB object models are dropped physically into a textured
room box and seen from sampled camera poses. The renderer writes z-buffer
depth at 0.1 mm per code: depth is noise-free and piecewise planar, with exact
integer ramps on planes, sharp occlusion edges and no sensor holes. 65535 is
the saturation code for anything beyond 6.5535 m.

## Source and license

- Pinned: `https://huggingface.co/datasets/bop-benchmark/hb/resolve/985ebaef7b1bd4bffb2039f18dd81faa647fd060/hb_train_pbr.zip`.
  The zip is 23,738,651,296 B, ZIP64, LFS sha256 `f51a0479…29bd`, with 2,082,301
  entries.
- License: CC0 1.0 Universal. Evidence:
  - The HB entry on the BOP datasets page reads "license: CC0 1.0 Universal".
    "PBR-BlenderProc4BOP training images" (`hb_train_pbr.zip`) is one of that
    entry's downloads.
  - The HF card front matter says `license: cc0-1.0`.

## Selection

- All 50 `train_pbr` scenes are used. Each scene has 1000 frames (ids 0..999,
  confirmed from every `scene_camera.json`).
- From each scene, 8 evenly spaced frames are taken: 0, 125, 250, ..., 875.
- There is no content filtering. Far-clip frames are kept.
- All 50 `scene_camera.json` files are byte-identical: one set of intrinsics
  and `depth_scale` 0.1 everywhere. Both `download.sh` and `build.sh` check
  `depth_scale == 0.1` for every selected frame.
- RGB, masks and GT JSON are not collected.

## How the bytes are fetched

The zip is never downloaded. `discover.sh` (already run; output pinned in
`scripts/members.tsv`) works as follows:

1. Range-reads the 64 KiB tail and parses the EOCD64.
2. Maps the 205 MB central directory coarsely: one 16 KiB slice every 2 MiB.
   Central-directory entries are interleaved per frame (rgb, depth, masks) and
   ordered by (scene, frame).
3. Runs an interpolation search with 16 KiB slices, resyncing on `PK\x01\x02`,
   to find each needed entry. It parses ZIP64 extra fields for 64-bit offsets.
4. For each member, records:
   - the local header offset;
   - the range end (the next entry's local offset minus 1);
   - the compressed and uncompressed sizes;
   - the CRC32.

Discovery transferred about 13 MB in 770 range requests. `download.sh` then
fetches 450 member ranges, 131,284,111 B in total. For each one it:

- requires HTTP 206, an exact `Content-Range` total, and `X-Linked-ETag` equal
  to the pinned LFS sha256;
- re-reads the local header (name, method 8, sizes, local extra length);
- inflates with raw deflate and checks the size and CRC32;
- checks the PNG IHDR (640x480, 16-bit grayscale, non-interlaced) or the
  `scene_camera.json` depth_scale.

Re-runs skip members already extracted and CRC-valid.

## Build and verify

`scripts/hbpbr.py` (pure standard library) does the build and verify steps:

- strict PNG decoding: chunk CRCs, contiguous IDAT, all 5 filter types with
  bpp 2, then big-endian to little-endian;
- one `.bin` per frame under
  `samples/<id>/pbr_rendered_depth_u16/scene<SSSSSS>_frame<FFFFFF>_h480_w640_u16le.bin`,
  plus `index/<id>/samples.jsonl`. Each index row carries per-frame min/max
  (from the stored uint16), distinct count, zero and 65535 fractions, and the
  mode fraction;
- `filtered/<id>/ingest_stats.json`, with series 65535 and zero fractions and
  a horizontal-delta histogram and entropy.

`verify.sh` re-decodes every PNG, requires byte identity with the stored
samples, and re-computes every statistic. It gates each frame: non-constant,
at least 64 distinct values, zero fraction at most 0.05. It gates the series:
no value covers 80% or more of all values. It also checks the manifest totals.

## Probe observations

- Frames tested: scene 0 frame 125, scene 49 frame 875.
- 0 zeros, 0 far-clip pixels.
- 25.6k and 29.0k distinct codes. Ranges 1656..37927 and 4659..34459.
- Every PNG row uses filter type 0, which is why compressed members are about
  335 KB.
- The scout saw one frame (out of 6) with 63% of pixels at 65535, where the
  camera looked past the room. Expect a nonzero but small series far-clip
  fraction.

## Novelty and risks

- No rendered or synthetic depth family exists locally (novelty.py: no term
  matches).
- The nearest u16 families are real sensor depth:
  - `tum_rgbd_depth_u16` (Kinect v1 structured light);
  - `cvut_tless_kinect2_tof_depth_frames_u16` (ToF, 10.27-code lattice,
    holes).
- The expected differentiator is the noise-free planar regime (small,
  smooth deltas and no 0 holes).

## Realized build (2026-12-21)

- 400 frames, 122,880,000 values, 245,760,000 bytes. Downloads stored on
  disk: 138,967,423 bytes.
- Series: zero fraction 0.0, 65535 fraction 0.0523 (also the mode), 64,350
  distinct values.
- 58 of 400 frames contain far-clip pixels; the worst frame is 80.3% 65535.
  They are kept by design (no content filtering).
- Inner value range 1186..65534. Distinct codes per frame range from 2,257 to
  55,528.
- Horizontal deltas (inner pixels): 4.7% exactly 0, 27% within ±3, entropy
  6.76 bits.
- `tools/autocollect/strict_v2.py gate`: verdict STRONG, no clone, no sibling,
  fill or interleave warning.
  - best_bf 4.467, top op `zl.delta_int`, gap -0.57%.
  - Nearest neighbour: `tr_train:power_global_active`, fdist 0.48.
  - `mode_share` 0.634 is the maximum over 6 sampled frames, not series-wide.
  - Neither real-sensor depth family (`tum_rgbd_depth_u16`,
    `cvut_tless_kinect2_tof_depth_frames_u16`) appears among the nearest
    neighbours.
