# hf_grandtour_zed2i_stereo_depth_mm_u16

This recipe collects native 16-bit metric depth frames (millimetres, `0` = invalid) from the
Stereolabs ZED 2i stereo camera on the ETH Zurich RSL **GrandTour** ANYmal D legged
robot. Each sample is one full 1920x1080 depth frame. The frames come from the
`images/zed2i_depth_image.tar` archives on Hugging Face
(`leggedrobotics/grand_tour_dataset`, revision `af6b6dd6f91696f8ec8c98134e195514834911b2`).

## Scope

- **Missions.** 47 of the 51 mission directories ship a non-empty
  `zed2i_depth_image.tar`, and all 47 are used. The four without one are
  2024-10-29-09-53-44, 2024-11-04-16-05-00, 2024-11-04-16-52-38 and
  2024-11-15-15-07-36. Each tar's size and Git-LFS sha256 are pinned in
  `sources.tsv`, which was resolved by `discover.sh`.
- **Picks.** Each mission contributes three frames, at 25, 50 and 75 % of its
  tar size. That gives at most 141 frames of 4,147,200 bytes each, about 585 MB.
- **Realized.** 139 frames, 576,460,800 bytes, from all 47 missions. Two picks
  were dropped for having too many invalid pixels: 2024-11-14-14-36-02 at 50 %
  (97.5 % zeros) and at 75 % (89.0 % zeros). No near-duplicates were found: the
  highest same-mission lattice agreement is 0.50. The member names and sha256 of
  all 141 picks are pinned in `picks_pinned.tsv`.
- **Exclusions.** A frame is dropped, and the drop is logged in
  `build_stats.json`, in any of these cases:
  - 80 % or more of its pixels are invalid (0);
  - it has fewer than 256 distinct values;
  - it nearly duplicates an earlier pick of the same mission, which happens
    when the robot stands still.
- **Download size.** Only byte windows are downloaded: 141 windows of 2 MiB,
  about 296 MB. Whole tars, 165.9 GB in total, are never fetched.

## Pipeline

1. **`download.sh`**
   - Re-checks every pinned tar size and LFS oid through the HF `paths-info`
     API, and checks that the HF README names GrandTour.
   - Range-GETs each window through the resolve URL (`-L` every time).
   - Runs `scripts/windows.py check` on every window. The check needs one
     complete depth-PNG member, valid chunk CRCs, IHDR 1920x1080 16-bit gray
     non-interlaced, and the right inflated length. A window with no complete
     member is widened to 8 MiB.
   - Writes `picks.tsv` and `windows_sha256.tsv`. Once `picks_pinned.tsv` has
     been recorded in the recipe, every member name and sha256 must match it.
2. **`build.sh`**
   - Runs the parser self-test (`scripts/selftest.py`) on synthetic input:
     PNGs using all five filter types, plus pax, ustar and GNU tars cut at
     every 512-byte offset.
   - Resyncs each window to its first complete `zed2i_depth_image/NNNNNN.png`
     member. A header counts only with the ustar magic and a valid checksum;
     a pax header in front of it is honoured.
   - Decodes the PNG and writes `<mission>_<frame>.bin` as raw LE uint16.
3. **`verify.sh`** re-derives every sample without the build helper module.
   - It resyncs with the stdlib `tarfile` module and decodes with a separately
     written PNG decoder.
   - It re-applies the exclusion rules and compares sample bytes, index rows
     and manifest totals.
   - It rejects constant or byte-identical frames.

## Material

The depth is the ZED 2i stereo estimate exported by the dataset authors. In the
139 kept frames, 0.4–79.7 % of pixels are zero (median 28.8 %). The 4 probe
frames had up to about 14k distinct values each. Valid depths start at about
690 mm, and the maximum over all frames is 15,000 mm, which looks like a range
cap. The ZED depth mode used is not
documented, so this recipe does not claim one.

The recipe does not mix in the ZED confidence images, the RealSense
`depth_camera_*` tars or the RGB images.

## License

The data is under CC BY-SA 4.0, as stated on https://grand-tour.leggedrobotics.com/. The HF
card metadata says `mit`, which covers the software. Credit RSL / ETH Zurich and keep
derivatives under the share-alike terms.
