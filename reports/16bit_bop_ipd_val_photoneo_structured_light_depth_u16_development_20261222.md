# BOP IPD validation Photoneo structured-light depth uint16 development

## Outcome

Accepted `bop_ipd_val_photoneo_structured_light_depth_u16`. It holds every real depth frame captured by the Photoneo industrial phase-shift structured-light 3D scanner of the Intrinsic IPD rig in the 15 validation scenes of the BOP Challenge Industrial Plenoptic Dataset. The scenes are bins of reflective metal industrial parts.

The 16-bit corpus already has depth maps from other sensor regimes:
- `tum_rgbd_depth_u16`: Kinect v1 PrimeSense structured light, 640x480;
- `cvut_tless_kinect2_tof_depth_frames_u16`: Kinect v2 time-of-flight;
- `bop_hb_blenderproc_pbr_rendered_depth_u16`: synthetic renders;
- `dsec_lidar_gt_event_disparity_u16`: disparity.

This family is a new source within the known depth-map modality. It differs in four ways: 5 Mpx frames, an exact 1 mm step of 0.1 mm codes, about 60% specular and shadow dropout, and an industrial phase-shift sensor. Strict v2 measures it as STRONG.

## Source and rights

- Source: Hugging Face `bop-benchmark/ipd`, pinned revision `1fe57dbe4807598088c145a15c5bf94084e34191`, file `ipd_val.zip`.
  - 6,071,197,868 B, ZIP64, 6,346 entries.
  - LFS sha256 `da5cfa79c67235994375baaebc83919dd6b2c5296d4b75712e53dc9954666884`.
- Access: anonymous HTTPS byte ranges for 103 members only (88 `val/<scene>/depth_photoneo/<frame>.png` and 15 `scene_camera_photoneo.json`), 88,445,297 B transferred. The zip is never downloaded.
- Integrity checks on every range:
  - HTTP 206 and an exact Content-Range total;
  - X-Linked-ETag equal to the pinned LFS sha256;
  - local header name, method and sizes, including the ZIP64 local extra;
  - inflated CRC32 and size against the pinned central-directory values in `scripts/members.tsv`, which `discover.sh` can re-derive.
- License: CC BY 4.0.
  - The HF card front matter at the pinned revision reads `license: cc-by-4.0`.
  - The upstream `intrinsic-ai/ipd` README states that its LICENSE.md covers code only, and that "the dataset license is listed on the Hugging Face dataset page".
  - The BOP datasets page lists IPD as "CC BY-SA 4.0 (custom license available upon request)". The manifest records this too. Both licenses are open and allow redistribution with attribution.
- Citation: Kalra et al., "Towards Co-Evaluation of Cameras, HDR, and Algorithms for Industrial-Grade 6DoF Pose Estimation", CVPR 2024.

## Shape and conversion

- Natural record: one Photoneo depth PNG (2064x1544, 16-bit grayscale, non-interlaced), emitted as one raw little-endian uint16 raster of 3,186,816 values, row-major (y, x).
- Selection: every val `depth_photoneo` frame, 6 per scene and 4 in scene 000004. There is no sub-sampling or content filtering.
- Exclusions:
  - the test split (an 83 GB multi-part archive);
  - FLIR `depth_cam1-3` reprojections;
  - rgb, AOLP/DOLP and masks;
  - synthetic `train_pbr`.
- Decode: strict pure-stdlib PNG decoding (chunk CRCs, contiguous IDAT, complete zlib stream, filters 0–4 with bpp 2), then a big-endian to little-endian swap. All 135,872 source rows use filter 0.
- No rescaling, clipping or cropping, and no division down to the 1 mm step.
- Unit: 0.1 mm per code. `depth_scale` is 0.1 in all 15 `scene_camera_photoneo.json` files, and the intrinsics are identical everywhere. 0 means no measurement and is kept in place.
- Scene structure (found by the judge): in every scene, frames {0,2,4} are one object geometry and {1,3,5} are another.
  - Within a group, the mean difference on co-valid pixels is 5–10 codes and only 45–65% of values are exactly equal.
  - Between groups, the difference is 640–880 codes.
  - Each geometry was therefore captured 3 times under different conditions. Mean zero fraction falls with the capture index: 0.66, 0.61, 0.53.
  - These are correlated re-captures with independent noise and dropout, not duplicates: all 88 sha256 values are unique and per-frame zlib size varies 1.7x within a scene. This gives about 30 distinct geometries.

## Accepted output

- Primary samples: 88 (15 scenes)
- Primary values: 280,439,808
- Primary bytes: 560,879,616
- Sample size: 3,186,816 values (6,373,632 B) each, so the median is 3,186,816
- Per-frame zero fraction: min 0.468, median 0.599, max 0.761. No frame is above 0.8.
- Series zero fraction: 0.601 (mode 0). Strict v2 sampled mode share is 0.755.
- Distinct values: 1,218 for the series, 667–1,011 per frame
- Nonzero range: 15,970–36,300 (1.6–3.6 m). Values above 26,100 are about 1e-6 of the total.
- Nonzero values on the 10-code step: 100%
- Nonzero horizontal deltas: 46.1% are 0, 80.0% have |delta| <= 10, and the entropy is 2.42 bits
- Strict v2: STRONG.
  - Best depth-3 bruteforce ratio is 8.81, with top op `zl.divide_by_gcd`.
  - The production model is 4.17% worse (gap_pct -4.17).
  - Nearest family is `tr_ood:dwd_radolan_rw_precip_words_u16` at fdist 0.708 (d_bf 1.73).
  - Redundant series, sibling clones, fill warnings and interleave warnings are all empty.

## Judge checks

- `gate.py`: I re-ran it; PASS with no warnings.
- `verify.sh`: I re-ran it; exit 0. All 88 frames re-decoded byte-identical, stats and gates recomputed, manifest totals matched. build.sh and verify.sh use local files only, and network I/O appears only in download.sh and discover.sh, through curl.
- Independent decode: my own minimal struct-based decoder for 2 frames (scene000006/3, scene000014/5) matched the stored samples exactly.
- Bytes:
  - Centre and quantile values match 1.6–2.6 m bin-picking depth.
  - Horizontal and vertical delta magnitudes are similar, which confirms the orientation.
  - Right-edge columns are fully zero, consistent with the edge of the projector field.
  - No nonzero value is off the 10-code step, and 0 is the only sentinel.
  - The width is native uint16 and uses the upper byte.
- Near-duplicates: the pairwise frame-similarity matrices for scenes 000000 and 000009 show the 2 geometries × 3 captures structure described above. Because the captures are independent noise and dropout realizations and make up the source's full natural record set, I judged this acceptable.
- Camera JSON: poses are identity and depth_scale is 0.1 in all inspected scenes.
- Rights: I fetched the pinned HF card (`license: cc-by-4.0`), the upstream GitHub README (it defers to the HF page) and the BOP datasets page (CC BY-SA 4.0). A grep of the recipe found no credentials.
- Novelty:
  - `novelty.py --terms`: no prior match outside this staging recipe; the only other hit is the accepted bop_hb renders, on `bop-benchmark`.
  - `--url` crashes with the known IPv6 tooling bug.
  - `--type/--instrument/--archive`: 0 matches.
  - `--vocabulary` and downstream listing: other 16-bit depth families exist (including `tum_rgbd_depth_u16` downstream), so the label is `new_source`, not `new_modality`.
- Minor documentation notes, not blocking:
  - The README's probe section still says to expect frames near 0.8 zeros; the realized max is 0.761.
  - The manifest's "roughly 16,000..30,000" range has a ~1e-6 tail up to 36,300.
  - The 2 × 3 capture structure is not mentioned in the README.
