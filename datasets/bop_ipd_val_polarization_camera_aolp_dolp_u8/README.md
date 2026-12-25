# BOP IPD validation: polarization-camera AoLP and DoLP, camera 1 (uint8)

88 real 3840x2160 8-bit polarization-camera frames from camera 1 of the Intrinsic
IPD bin-picking rig. They come from the 15 validation scenes of the BOP Challenge
IPD dataset (`ipd_val.zip`, Hugging Face `bop-benchmark/ipd`), which show bins
of reflective metal industrial parts. There are two primary series over the same
44 captures:

| Series | Quantity | Code meaning | Frames | Bytes |
| --- | --- | --- | --- | --- |
| `aolp_cam1_u8` | angle of linear polarization | 0..255 over 0..180 deg, **wrapped** (0 and 255 are adjacent angles) | 44 | 364,953,600 |
| `dolp_cam1_u8` | degree of linear polarization | 0..255 over 0..1 | 44 | 364,953,600 |

- Codes are written exactly as stored in the PNGs. AoLP is not unwrapped,
  re-centred or remapped. DoLP is not rescaled or clipped.
- Neither image has a missing-value sentinel. Every code is a valid value.
- AoLP and DoLP are the producer's polarization products. They are derived from
  the camera's polarizer-angle intensities, and this recipe does not recompute
  them.

## Source and license

- Pinned:
  `https://huggingface.co/datasets/bop-benchmark/ipd/resolve/1fe57dbe4807598088c145a15c5bf94084e34191/ipd_val.zip`.
  The zip is 6,071,197,868 B, ZIP64, LFS sha256 `da5cfa79…6884`, with 6,346
  entries. This is the same archive and revision as the accepted
  `bop_ipd_val_photoneo_structured_light_depth_u16`.
- Citation: A. Kalra et al., "Towards Co-Evaluation of Cameras, HDR, and
  Algorithms for Industrial-Grade 6DoF Pose Estimation", CVPR 2024,
  pp. 22691-22701.
- License: **CC BY 4.0**.
  - The HF card front matter at the pinned revision says `license: cc-by-4.0`
    (fetched 2026-12-25).
  - The current upstream GitHub README (`intrinsic-ai/ipd`, commit `ba2da0bd`,
    2026-10-14, by co-author V. Taamazyan) says: "LICENSE.md applies to the
    code that was previously hosted in this repository. The dataset license is
    listed on the Hugging Face dataset page."
- Discrepancy 1, the BOP page: the BOP datasets page, IPD entry, reads
  "license: CC BY-SA 4.0 (custom license available upon request)". The depth
  recipe records the same discrepancy.
  - Both licenses allow redistribution and derivatives with attribution.
  - If the BOP listing governed, the only extra obligation would be
    share-alike for derivatives.
- Discrepancy 2, the historical upstream README: before the 2026-10-14
  deprecation commit, the upstream README ended with "All dataset, code, and
  models available in this repository are given under the CC-BY NC SA
  license, and are intended for Non-Commercial use only."
  - That statement covered the repository's own original download links and
    the original non-BOP layout (per-exposure images).
  - The authors replaced it with the pointer to the HF card's CC BY 4.0.
  - This recipe follows the current statement, as the accepted depth recipe
    does, and discloses the history here for review.

## Real capture, not rendering

- The HF card's generic wording, "Image, depth, AOLP and DOLP data are rendered
  for each camera", describes the dataset's modalities. The synthetic renders
  are the separate `ipd_train_pbr.zip` split, which is not used here.
- The BOP datasets page says of the BOP-Industrial group (which includes IPD):
  "Test images are real, training images are synthetic". It does not state the
  status of IPD's val split explicitly.
- `val/` sits beside `depth_photoneo/`, the real Photoneo scanner depth with
  heavy specular dropout that the accepted depth recipe collects. The paper
  abstract says each physical scene is "captured with 13 well-calibrated
  multi-modal cameras including polarization and high-resolution structured
  light".
- The probed AoLP/DoLP frames show sensor statistics: DoLP has a noise floor
  at codes 9-14 (about 4% polarization on diffuse surfaces), and AoLP is
  near-uniform noise over weakly polarized regions.
- Conclusion: val is real capture. The evidence is consistent but indirect,
  since no source has a sentence saying "IPD val is real".
- Camera identity: the pre-deprecation upstream README names the rig's
  polarization camera "FLIR_polar". The BOP distribution labels the cameras
  only `cam1..3`. The model and native sensor resolution are not stated
  anywhere I could verify, so the recipe names no model.
- `scene_camera_cam1.json` gives a pinhole `cam_K` with no distortion terms
  (fx = fy = 3981.99, cx 1954.19, cy 1103.70, identical in all 15 scenes). The
  3840x2160 frames may therefore have been undistorted or resampled by the
  converter. That would be part of the published product, which is kept as
  stored.

## Why this is a separate family from the depth recipe

- Different members: `aolp_cam1/` and `dolp_cam1/` rather than
  `depth_photoneo/`. No byte is shared.
- Different sensor: the rig's polarization camera rather than the Photoneo
  structured-light scanner.
- Different quantity and width: polarization angle and degree as 8-bit codes,
  rather than 0.1 mm depth as 16-bit codes.
- Different statistics: the depth frames are about 60% zeros on a 1 mm lattice
  (zlib about 7x). AoLP is near-incompressible wrapped noise (zlib about 1.02x)
  and DoLP is a skewed low-value distribution (zlib about 1.3x).

## Selection and homogeneity

- Camera 1 only. `cam2`/`cam3` are sibling units of the same camera type and
  the same quantity, so emitting them would create intra-recipe clones.
- For both series, frame positions 0, 2 and 4 of each scene's sorted cam1
  frame list are kept. Scene 000004 has only 4 frames, so positions 0 and 2.
  That gives 44 frames per series, with the same (scene, frame) pairs in both.
- Why not every frame: all 88 frames x 2 series would be 1.46 GB, over the
  1 GB cap. Taking 44 + 44 gives 729,907,200 B. Every scene stays represented
  and no natural record is cropped or tiled.
- Each series is one scalar quantity from one camera on one lattice (2160 rows
  x 3840 columns, row-major). AoLP and DoLP are different quantities with
  clearly different statistics, so they are not sibling clones of each other.
- The test split (an 83 GB split archive that cannot be range-read member by
  member), RGB, depth, masks and GT are not collected.

## How the bytes are fetched

`discover.sh` has already been run, and its output is pinned in
`scripts/members.tsv`. It:

1. range-reads the zip tail and parses EOCD64;
2. reads the whole 719,223 B ZIP64 central directory;
3. requires 88 `aolp_cam1` and 88 `dolp_cam1` frames with identical per-scene
   frame sets;
4. selects the frames;
5. pins each member's local offset, range end (the next entry's offset minus
   1), sizes and CRC32;
6. checks the 15 `scene_camera_cam1.json` members (frame ids equal the scene's
   cam1 frame ids, each with a 9-element `cam_K`).

`download.sh` fetches 103 member ranges (554,569,587 B). For each range it:

- requires HTTP 206, an exact `Content-Range` total, and `X-Linked-ETag`
  equal to the pinned LFS sha256;
- re-reads the local header (name, method 8, CRC and sizes, including the ZIP64
  local extra);
- inflates the member and checks its size and CRC32;
- checks the PNG IHDR (3840x2160, 8-bit, colour type 0, non-interlaced) or the
  camera json.

Re-runs skip members already extracted and CRC-valid.

## Build and verify

`scripts/ipdpol.py` is pure standard library.

- `selftest`:
  - builds synthetic 8-bit PNGs that use each of the five filter types, alone
    and mixed, and decodes them with both decoders;
  - checks rejection of bad chunks, layouts, filter type 5 and wrong sizes;
  - builds a synthetic ZIP64 archive with directory entries and a 4-frame
    scene, and checks frame selection and member CRC handling.
- `build`:
  - decodes with a fast unfilter (Sub is a C-level prefix sum, Up is a SWAR
    add);
  - writes `samples/<id>/<series>/scene<S>_frame<F>_h2160_w3840_u8.bin`;
  - writes `index/<id>/samples.jsonl`, with per-frame min/max, distinct count,
    mode and its fraction, zero and 255 fractions, mean, and order-0 entropy,
    all from the stored bytes;
  - writes `filtered/<id>/ingest_stats.json`, with the value histogram, a
    horizontal-delta histogram on every 8th row (including the |delta| >= 128
    wrap fraction for AoLP), and filter usage.
- `verify`:
  - re-decodes every PNG with an independent per-byte reference unfilter that
    follows PNG spec section 9;
  - requires byte identity with the stored samples;
  - recomputes all index statistics;
  - gates each frame: non-constant, at least 64 distinct values, no value at
    80% or more;
  - gates each series: no value at 80% or more, at least 128 distinct values;
  - checks sha256 uniqueness across both series, the directory contents, and
    the manifest totals.

## Probe observations (2 full frames, scene 000000 frame 000000)

| Measure | AoLP | DoLP |
| --- | --- | --- |
| Distinct codes | 256 | 256 |
| Mode | 212 (0.58%), bimodal near 60 and 212 | 11 (2.7%) |
| Mean | 120.3 | 30.8 |
| Fraction of code 0 / code 255 | 0.38% / 0.38% | 0.24% / 0.42% |
| Order-0 entropy | 7.94 bits | 6.26 bits |
| zlib-6 ratio | 1.019 | 1.295 |
| Horizontal delta = 0 | 3.5% | 7.3% |
| Horizontal \|delta\| >= 128 (wrap) | 6.7% | 0.02% |
| PNG filter rows | all Sub | all Sub |
| Decode time, fast / naive | 0.4 s / 1.6 s | 0.3 s / 1.6 s |

## Realized build (2026-12-25)

- 88 samples, 729,907,200 B: 44 AoLP + 44 DoLP frames of 8,294,400 uint8
  values each. Build takes 73 s; verify takes 175 s, and every frame
  re-decoded byte-identical with the naive reference unfilter.
- AoLP series: all 256 codes, mode 212 at 1.85%, code 0 at 0.42% and code
  255 at 0.43%, order-0 entropy 7.87 bits. Horizontal delta = 0 for 5.0% of
  pairs; |delta| >= 128 (the 0/255 wrap) for 7.1%.
- DoLP series: all 256 codes, mode 255 (saturation) at 6.3%, zero at 1.37%,
  order-0 entropy 6.84 bits. Horizontal delta = 0 for 13.1% of pairs.
- Frame position 4 of each scene differs visibly from positions 0 and 2:
  DoLP entropy is about 7.5 bits instead of about 6.1, there are more
  saturated 255 codes, and AoLP entropy is lower (about 7.4 instead of about
  7.85). This is consistent with a different capture condition at that frame
  index, such as exposure or lighting. The cause is not verified. These
  frames are kept, because they are real captures of the same quantity.
- Strict v2 (`zlsim.py gate`) verdict: **OK**. There are no redundant
  series, no sibling clones, and no fill or interleave warnings.
  - aolp_cam1_u8: best_bf 1.221, gap -1.46%. Nearest family is
    carotid2_sbfsem_bse_u8 (SBF-SEM electron micrographs) at fdist 0.190.
    Against that family, d_bf is 0.5% and c_top3 is 0.8%, so the two
    compress almost identically with OpenZL. It is still not a clone,
    because the feature distance is above the 0.15 threshold. Next nearest
    is the off-axis DHM holograms at fdist 0.20.
  - dolp_cam1_u8: best_bf 1.414, gap -1.06%. Nearest family is the EM122
    beam-quality factor at fdist 0.210, d_bf 23%.
  - AoLP and DoLP are not sibling clones of each other.

## Risks

- AoLP is only marginally distinct. It is compression-equivalent to SBF-SEM
  BSE u8 (d_bf 0.5%) and is separated only by feature distance (0.19 against
  the 0.15 threshold). Like other noise-dominated u8 imagery, it compresses
  only about 1.22x at best.
- The camera model is not verified (see above).
- The license discrepancies are listed above.
