# BOP IPD validation: Photoneo structured-light depth (uint16, 0.1 mm)

All 88 real depth frames (2064x1544, native uint16) captured by the Photoneo
structured-light industrial 3D scanner of the Intrinsic IPD rig. They cover
the 15 validation scenes of the BOP Challenge IPD dataset (`ipd_val.zip`,
Hugging Face `bop-benchmark/ipd`). The scenes are bins of reflective metal
industrial parts. There are 6 frames per scene, and 4 in scene 000004.

- Units: 0.1 mm per code (`depth_scale` 0.1 in every
  `scene_camera_photoneo.json`).
- Lattice: in the probes, every nonzero code was a multiple of 10, so the
  real resolution is an exact 1 mm lattice. Values are stored natively and
  are never divided down to that lattice.
- Missing values: 0 means no measurement (shadow, specular dropout on metal,
  outside the projector field). Dropout is heavy, at 55-75% zeros per frame
  in the probes. It is kept in place.

## Source and license

- Pinned:
  `https://huggingface.co/datasets/bop-benchmark/ipd/resolve/1fe57dbe4807598088c145a15c5bf94084e34191/ipd_val.zip`.
  The zip is 6,071,197,868 B, ZIP64, LFS sha256 `da5cfa79…6884`, with 6,346
  entries.
- Citation: A. Kalra et al., "Towards Co-Evaluation of Cameras, HDR, and
  Algorithms for Industrial-Grade 6DoF Pose Estimation", CVPR 2024,
  pp. 22691-22701.
- License: **CC BY 4.0**.
  - The HF card front matter at the pinned revision says
    `license: cc-by-4.0`, and the HF API `cardData` agrees.
  - The upstream GitHub repository (`intrinsic-ai/ipd`) says: "The dataset
    license is listed on the Hugging Face dataset page."
- Third-party note: the BOP datasets page, IPD entry, reads "license: CC
  BY-SA 4.0 (custom license available upon request)". The screener had
  described this as an older listing. On 2026-12-22 the text is still live
  on the BOP page.
  - Both licenses allow redistribution and derivatives with attribution.
  - If the BOP listing governed, the only extra obligation would be
    share-alike for derivatives. Share-alike recipes are already accepted
    (for example `dsec_lidar_gt_event_disparity_u16`).

## Selection

- Every `val/<scene>/depth_photoneo/<frame>.png` is taken: 88 frames, with
  no sub-sampling and no content filtering.
- The test split is excluded. It is an 83 GB split archive
  (`ipd_test_all.zip` + `.z01`), which cannot be range-read member by member.
- Each scene's `scene_camera_photoneo.json` must list exactly that scene's
  depth frame ids, each with `depth_scale` 0.1 and a 9-element `cam_K`. All
  15 scenes pass, and the intrinsics are identical everywhere (fx 2320.26,
  cx 1053.13, cy 805.064). Discovery would have excluded a scene with a
  different scale rather than rescale it.
- Not collected:
  - `depth_cam1-3` (depth reprojected into the FLIR polarization camera
    views);
  - `rgb_*`, `aolp_*`, `dolp_*`, masks and GT JSON;
  - the synthetic `train_pbr` renders.

## How the bytes are fetched

The 6 GB zip is never downloaded. `discover.sh` (already run; output pinned
in `scripts/members.tsv`):

1. range-reads the 64 KiB tail and parses EOCD64;
2. reads the whole 719,223 B central directory and parses ZIP64 extra fields
   (the 64-bit offsets of scenes 000010-000014);
3. checks that central-directory order equals local-offset order;
4. pins, for each member: local offset, range end (the next entry's local
   offset minus 1), compressed and uncompressed sizes, and CRC32;
5. fetches the 15 camera json members and checks them.

`download.sh` then fetches 103 member ranges, 88,445,297 B in total. For each
range it:

- requires HTTP 206, an exact `Content-Range` total, and `X-Linked-ETag`
  equal to the pinned LFS sha256;
- re-reads the local header (name, method 8, CRC and sizes, including any
  ZIP64 local extra);
- inflates the raw deflate stream and checks the size and CRC32;
- checks the PNG IHDR (2064x1544, 16-bit grayscale, non-interlaced) or the
  camera json.

Re-runs skip members already extracted and CRC-valid.

## Build and verify

`scripts/ipdpho.py` (pure standard library) does the build and verify steps:

- strict PNG decoding: chunk CRCs, contiguous IDAT, all 5 filter types with
  bpp 2, then big-endian to little-endian. The Up filter uses a carry-free
  big-int SWAR add, which is checked against a naive add in `selftest`;
- one `.bin` per frame under
  `samples/<id>/photoneo_depth_u16/scene<SSSSSS>_frame<FFFFFF>_h1544_w2064_u16le.bin`,
  plus `index/<id>/samples.jsonl`. Each index row carries per-frame min/max
  (from the stored uint16), distinct count, zero fraction, mode fraction,
  nonzero min/max, and the fraction of nonzero values on the 10-code lattice;
- `filtered/<id>/ingest_stats.json`, with series zero and lattice fractions,
  a nonzero horizontal-delta histogram and entropy, the per-frame zero
  fraction range, and warnings.

`verify.sh` re-decodes every PNG, requires byte identity with the stored
samples, and re-computes every statistic. It gates each frame: non-constant,
at least 64 distinct values, zero fraction at most 0.98, nonzero minimum at
least 1000. It gates the series: no value covers 80% or more of all values.
It also checks the manifest totals. A frame with a zero fraction above 0.8
only produces a warning: it is reported, not cropped.

## Probe observations (2 full frames)

The two frames are `val/000014/depth_photoneo/000005` and
`val/000000/depth_photoneo/000000`.

| Measure | 000014/000005 | 000000/000000 |
| --- | --- | --- |
| Zero fraction | 0.565 | 0.754 |
| Distinct codes | 758 | 990 |
| Nonzero range | 17310..29750 | 16120..26000 |
| Nonzero values on the 10-code lattice | 100% | 100% |
| Nonzero horizontal deltas equal to 0 | 58% | 37% |
| zlib-6 ratio | 6.6 | 7.9 |

- Every PNG row seen uses filter type 0.
- The top rows are about 95-98% zeros.
- The scout reported 0.588-0.595 zeros on two other frames.
- Expect a few frames near the 0.8 warning threshold.

## Realized build (2026-12-22)

- 88 frames, 280,439,808 values, 560,879,616 B. Every frame decoded and was
  re-verified byte-identical.
- Per-frame zero fraction: min 0.468, median 0.599, max 0.761. No frame is
  above 0.8, so there are no warnings.
- Series: zero fraction 0.601 (the mode is 0), 1,218 distinct values, and
  100% of nonzero values on the 10-code lattice.
- Nonzero horizontal deltas: 46.1% are 0, 80.0% have |delta| <= 10, and the
  entropy is 2.42 bits.
- All 135,872 PNG rows use filter type 0.

## Novelty and risks

- `novelty.py --terms photoneo phoxi plenoptic bop-benchmark/ipd ipd_val
  structured_light` finds no match in recipes, the registry or downstream.
  It was run with `--terms` only, because `--url` crashes ('Invalid IPv6
  URL') on a malformed URL in an existing recipe, a known tooling bug.
- Nearest local families:
  - `tum_rgbd_depth_u16`: Kinect v1 PrimeSense structured light, 640x480,
    1/5000 m codes, disparity-quantised steps.
  - `cvut_tless_kinect2_tof_depth_frames_u16`: Kinect v2 time-of-flight, a
    quasi-lattice of about 10.27 codes, small frames.
  - `bop_hb_blenderproc_pbr_rendered_depth_u16`: synthetic, noise-free, no
    holes, 0.1 mm codes off-lattice.
  - `diode_val_laser_depth_f32`: FARO laser scanner depth, float32. It is a
    different width.
- Expected differentiators of this family:
  - an industrial phase-shift scanner;
  - an exact 1 mm lattice of 0.1 mm codes, so deltas are multiples of 10;
  - more than 50% dropout zeros;
  - 5 Mpx frames.
- Strict v2 (`tools/autocollect/strict_v2.py gate`, 2026-12-22): verdict
  STRONG, not redundant, no fill or interleave warnings (sampled mode share
  0.755). Nearest by features: `dwd_radolan_rw_precip_words_u16`, fdist 0.708
  but d_bf 1.73. Nearest by compression ratio: `tcia_cmmd_mammography_u16`
  (d_bf 0.04) and `dsec_lidar_gt_event_disparity_u16` (d_bf 0.07), both with
  fdist above 0.8. Best depth-3 bruteforce ratio 8.81 (top op
  `zl.divide_by_gcd`, which picks up the 10-code lattice). The production
  model's ratio is 4.2% lower (gap -4.17%).
- The exact Photoneo model (PhoXi vs MotionCam-3D) is not stated on the HF
  card. The recipe only says "Photoneo structured-light scanner", as Kalra et
  al. (CVPR 2024) describe the rig.
