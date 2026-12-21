# DSEC LiDAR ground-truth disparity, left event-camera frame (uint16)

Native uint16 ground-truth stereo disparity maps from **DSEC: A Stereo Event
Camera Dataset for Driving Scenarios** (Gehrig, Aarents, Gehrig, Scaramuzza,
RA-L 2021, UZH Robotics and Perception Group). The maps come from accumulated
Velodyne VLP-16 LiDAR scans projected into the rectified left Prophesee
event-camera frame (640x480). They use the KITTI convention: `code =
disparity_px * 256`, and `0` means no ground truth.

- Source: <https://dsec.ifi.uzh.ch/dsec-datasets/download/>. Format:
  <https://dsec.ifi.uzh.ch/data-format/> ("Disparity maps are saved as
  1-channel 16-bit PNG files ... A value of 0 indicates an invalid pixel ...
  disp[y,x] = ((float)I[y,x])/256.0").
- License: **CC BY-SA 4.0**, stated on <https://dsec.ifi.uzh.ch/> (download.sh
  re-checks the statement). Commercial use is allowed. Attribute Gehrig et al.,
  DSEC, RA-L 2021. Derivatives must stay under CC BY-SA 4.0.

## Scope

- All 41 training sequences on the download page (`sequences.txt`): the
  Interlaken, Thun and Zurich city drives.
- Only `<seq>_disparity_event.zip` (left event-camera frame). Not collected:
  `disparity_image` (1440x1080 RGB frame, different geometry and baseline),
  optical flow, events, images and the test split.
- In each zip, the PNG members are sorted by filename (timestamp order) and 16
  evenly spaced ones are taken (`round(i*(n-1)/15)`). That gives 656 maps out of
  the 26,384 available. Sequences hold 118 to 1,442 maps each.
- Output: 656 samples x 307,200 uint16 values = **403,046,400 bytes**, one
  sample per disparity map, row-major `(y, x)`, little-endian.

## Acquisition: range-fetched ZIP members

The whole zips total 3.27 GB. `discover.sh` was run once (2026-12-20) and only
reads metadata:

1. a suffix-range GET of each zip's tail, for the EOCD (no ZIP64 in practice,
   but it is handled);
2. a range GET of the central directory;
3. selection of the members;
4. a range GET of each selected 30-byte local header plus its name. The
   local-header extra length can differ from the central directory's.

The result is pinned in `members.tsv` (SHA-256 checked by download.sh). Each
row holds the sequence, member, zip size, Last-Modified, local header offset,
exact byte range `[local header .. end of DEFLATE data]`, compressed and
uncompressed size, CRC32, flags, method, and the member's rank in the zip.

`download.sh` takes these steps:

- checks the members.tsv hash and the license statement;
- per sequence, runs a 2-byte range GET and requires the `Content-Range` total
  to equal the pinned zip size (a re-packed zip would move every offset);
- per member, fetches the exact range (84,348,764 bytes in total), checks its
  length, parses the local header (the name must match), raw-inflates it
  (method 8), and requires the CRC32 and size to match the central directory;
- checks the PNG IHDR (640x480, 16-bit, colour type 0, no interlace).

Only the validated PNG is kept (84.9 MB). Re-runs skip members whose CRC
already matches. Requests are spaced by `DSEC_SLEEP` (0.15 s) because the host
is a single university server.

## Build and verify

- `build.sh` first runs the decoder self-test. It covers synthetic 16-bit PNGs
  using all five filter types and mixed filters, split IDAT, big-endian edge
  values, and a synthetic zip with stored and deflated members plus CRC
  corruption detection. It then decodes each PNG with the pure-stdlib decoder
  in `scripts/dsec_zip.py`, writes the codes unchanged (no /256, no remap),
  computes index min/max from the stored uint16, and writes
  `filtered/<id>/ingest_stats.json`.
- `verify.sh` re-decodes every downloaded PNG and byte-compares it with the
  sample. It checks every index field and the order against `members.tsv`, and
  requires 41 x 16 maps and no constant map. The aggregate valid fraction must
  fall in [0.02, 0.95], at least 95% of valid codes must be >= 256 (disparity
  of 1 px or more, so the 16-bit width is honest), and at most 10% of maps may
  have under 1% valid pixels. Manifest `sample_count` and `total_size_bytes`
  must match.

## Expected characteristics and caveats

- **Zero fill is high (~79% on probe maps), and that is genuine.** LiDAR
  ground truth is semi-dense: there is no ground truth in the sky, the upper
  image or occlusions. The gate is expected to raise a fill warning on value 0.
  The zeros are kept in place as the native "invalid" code.
- Valid codes on the probe maps run from 1746 to 19088 (disparity about 6.8 to
  74.6 px), i.e. 11 to 15 significant bits.
- Maps inside one sequence are temporally spaced: about 0.8 s apart for the
  shortest sequences and about 9.6 s apart for the longest, since disparity is
  given at 10 Hz.
- Nearest local families: `middlebury_stereo_2005_2006_fullsize_gt_disparity_u8`
  (8-bit, dense, integer-pixel structured light) and the dense Kinect depth
  rasters `tum_rgbd_depth_u16` and `cvut_tless_kinect2_tof_depth_frames_u16`
  (metric depth, not inverse depth on a 1/256 px lattice).
