# GrandTour ZED 2i stereo depth uint16 development

## Outcome

I accepted `hf_grandtour_zed2i_stereo_depth_mm_u16` from the ETH Zurich RSL GrandTour dataset on Hugging Face (`leggedrobotics/grand_tour_dataset`, revision `af6b6dd6f91696f8ec8c98134e195514834911b2`).

Each sample is one native 16-bit metric depth frame, in millimetres, from the Stereolabs ZED 2i passive stereo camera on the ANYmal D legged robot. Two GrandTour recipes are already accepted, and they cover different sensors and quantities: ANYdrive joint position (f32) and Hesai XT32 lidar intensity (u8). Depth maps already exist at 16 bits in the local corpus (TUM Kinect v1, T-LESS Kinect v2 ToF, BOP IPD Photoneo, BOP HB rendered). This recipe adds a different source: passive stereo on a legged robot, indoors and outdoors. On the bytes it is measurably distinct from those families (Strict v2 STRONG).

## Source and rights

- Source: 47 `<mission>/images/zed2i_depth_image.tar` files, 1.32–7.80 GB each and 165.9 GB in total. 51 mission directories exist; the 4 without a non-empty tar are excluded.
- Pinning: each tar's size and Git-LFS sha256 are in `sources.tsv` and are re-checked through the HF `paths-info` API at the pinned revision before any fetch. The member name and member sha256 of each of the 141 picks are in `picks_pinned.tsv`.
- Access: anonymous HTTP range GETs through the HF resolve URL, which redirects to the CDN. Only 141 windows of 2 MiB are fetched, 295,698,432 bytes; none needed widening.
- License: CC BY-SA 4.0 for the data. The project site states "All data is licensed under the Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0)", and "allowing use in both academic and commercial projects". Software is MIT, which is what the HF card metadata `license: mit` refers to. The recipe follows the data license, as the two accepted GrandTour recipes do.

## Shape and conversion

- Natural record: one tar member `zed2i_depth_image/NNNNNN.png`, a single ZED 2i depth exposure of 1920x1080 = 2,073,600 values. No tiling, no concatenation.
- Picks: three frames per mission, the first complete depth member in the 512-aligned window starting at 25, 50 and 75 % of the tar size. Picks within a mission are about 1,000–4,000 frames apart.
- Resync: the build accepts a tar header only with the ustar magic and a valid checksum, and it honours pax `x` headers. The member must lie wholly inside the window.
- Decode:
  - The PNG must have valid chunk CRCs and the expected IHDR: 1920x1080, bit depth 16, colour type 0, non-interlaced.
  - The IDAT chunks are inflated to 1080×3841 bytes.
  - Filters 0–4 are undone with bpp = 2, and the big-endian samples are swapped to little-endian.
  - Values are never rescaled, and 0 (invalid) is kept in place.
- Exclusions, logged in `build_stats.json`: a frame is dropped if 80 % or more of its pixels are 0, if it has fewer than 256 distinct values, or if it nearly duplicates an earlier pick of the same mission. Only 2 of 141 picks were dropped, 2024-11-14-14-36-02 at 50 % (97.5 % zeros) and at 75 % (89.0 % zeros).
- Not mixed in: ZED confidence maps, the RealSense `depth_camera_*` tars and the RGB images.

## Accepted output

- Windows fetched: 141. Samples kept: 139. Missions covered: 47 of 47.
- Primary values: 288,230,400 (2,073,600 per sample).
- Primary bytes: 576,460,800 (4,147,200 per sample).
- Zero (invalid) fraction per frame: 0.45 % to 79.7 %, median 28.8 %.
- Distinct values per frame: 941 to 14,336 (median about 14,000).
- Non-zero minimum per frame: 649 to 1,816 mm. The global maximum is 15,000 mm, the range cap, reached in 60 frames by only 1–14 pixels each.
- Highest same-mission lattice agreement: 0.50, against the 0.95 duplicate threshold.
- Aggregate SHA-256 of the samples concatenated in index order: `9a39abbbb75554f657cdbce1d5573b8cc72bededb9ebc8e1c7bea1cae360b1bd`.
- Strict v2: STRONG.
  - Nearest family: `local:umich_nclt_hokuyo_utm30lx_range_scans_u16`, at fdist 0.487, d_bf 0.45 and c_top3 0.47.
  - best_bf 9.13; production gap -13.77 %.
  - No redundant series, no sibling clones, no fill warnings and no interleave warnings.

## Judge checks

- **Gate.** `gate.py` passes with no warnings.
- **verify.sh.** I re-ran it myself and it returned verify=ok for 139 samples and 576,460,800 bytes. It is an independent re-derivation: stdlib `tarfile` resync, a second PNG decoder, then sha256 checks of every sample against the index and the manifest totals.
- **Pinned picks.** I re-ran `windows.py validate` in a `/tmp` scratch directory against `picks_pinned.tsv`, and all 141 picks matched with widened=0. `picks.tsv` is identical to `picks_pinned.tsv`.
- **Synthetic self-test.** It passes. It covers all five PNG filter types, multi-IDAT files, PNGs that should be rejected, and pax/ustar/GNU tars at every 512-byte offset.
- **Local only.** build.sh reads only the local windows. No script carries credentials.
- **Bytes.** I decoded 6 samples spread across missions with `array('H')`.
  - Depth surfaces are smooth, with a median horizontal step of 1–3 mm.
  - The last decimal digit is uniform, so there is no quantization or scaling lattice.
  - A hard 0 sentinel marks invalid pixels and a 15,000 mm ceiling caps the range.
  - The lowest-entropy frame (941 distinct values) is a close wall at 649–1,698 mm, a natural scene.
- **Homogeneity across processing batches.** All 141 PNG members share the IHDR/IDAT/IEND layout and the same encoder filter sets. Their tar mtimes span 2025-07-29 to 08-25, and the per-batch statistics are consistent: same cap, near-range floor medians 727–952 mm.
- **Rights.** I fetched the project site myself and confirmed the CC BY-SA 4.0 data statement. The site also notes a ZED2i depth/RGB intrinsics mismatch. That concerns registration, not depth values, and the revision is pinned.
- **Novelty.**
  - `novelty.py` shows no ZED/Stereolabs instrument and no GrandTour images/ tar anywhere.
  - `novelty.py --url` crashes on a malformed URL in another recipe (a tool bug), so I grepped the manifests instead. Only the two accepted GrandTour recipes reference `grand_tour_dataset`.
  - Downstream `transformer/source_data/le-u16` has no depth families.
  - The label is `new_source`, not `new_modality`, because 16-bit depth maps already exist locally.
- **Minor note.** `scripts/__pycache__` is a leftover in staging. It is gitignored repository-wide, so it will not be committed.
