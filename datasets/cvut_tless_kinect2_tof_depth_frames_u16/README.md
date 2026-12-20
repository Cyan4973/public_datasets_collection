# T-LESS v2 Kinect v2 time-of-flight depth frames (uint16, 0.1 mm)

280 native uint16 depth frames from the **Microsoft Kinect v2** (continuous-wave
time-of-flight) sensor of the T-LESS v2 dataset (CTU Prague, CC BY 4.0). They are
14 evenly spaced views from each of the 20 cluttered tabletop **test** scenes of
texture-less industrial objects. Each frame is the dataset's 720x540 depth image,
registered to the Kinect v2 RGB crop and stored in 0.1 mm units (`depth_scale: 0.1`
in every scene's `info.yml`). One frame is one sample (388,800 values, 777,600 bytes).

- Source: http://cmp.felk.cvut.cz/t-less/, files at http://ptak.felk.cvut.cz/darwin/t-less/v2/
- License: CC BY 4.0. The project page says "Please cite the following paper if you use
  the dataset. This work is licensed under Creative Commons Attribution 4.0
  International." Citation: Hodan et al., *T-LESS: An RGB-D Dataset for 6D Pose
  Estimation of Texture-less Objects*, WACV 2017.
- Output: `samples/cvut_tless_kinect2_tof_depth_frames_u16/kinect2_tof_depth_u16/scene<NN>_view<VVVV>_h540_w720_u16le.bin`
  (280 files, 217,728,000 bytes), plus `index/.../samples.jsonl` and
  `filtered/.../ingest_stats.json`.

## Acquisition (byte-range zip members only)

Each `t-less_v2_test_kinect_NN.zip` (290-397 MB, 6.84 GB in total) holds
`NN/rgb/0000-0503.png`, `NN/depth/0000-0503.png`, `NN/info.yml` and `NN/gt.yml`.
All members are deflate, there is no zip64, and the archive has 1,012 central
directory entries. The recipe never downloads whole zips:

1. `discover.sh` range-fetches the last 80,000 bytes of each zip (the EOCD and the
   ~63 KB central directory). It pins the zip Content-Length and ETag (the ETag
   encodes the size in hex, e.g. `116e0074-...` = 292,421,748). For `info.yml` and
   the selected depth members it pins the local header offset, the byte range up to
   the next member, the compressed and uncompressed sizes, and the CRC32. The result
   is `scripts/members.tsv` (300 rows).
2. `download.sh` fetches each member range with an HTTP Range request. It requires a
   206 response, an exact `Content-Range` whose total equals the pinned zip size,
   and the pinned ETag, so a changed upstream fails loudly. It then re-reads the
   local file header (signature, name, method 8, sizes; the local extra length is
   re-read rather than taken from the central directory), raw-inflates the data,
   and checks the uncompressed size and CRC32. Depth PNG headers must give 720x540,
   16-bit, colour type 0, non-interlaced. `info.yml` must list views 0..503 with
   `depth_scale: 0.1` and `mode: 0` for every selected view. Total transfer is
   31,912,082 bytes.

## Selection

All 20 test scenes; views `0, 36, 72, ..., 468` (14 per scene). The 504 views of a
scene are 7 elevation rings (75° down to 15°) of 72 azimuths each, so this rule
takes two opposite azimuths from every ring. Consecutive views are near-duplicates
(5° apart), which is why even spacing is preferred over density. Excluded: the
Primesense (structured-light) and Canon data, the `train_kinect` split (isolated
objects on a turntable), RGB images, and ground-truth poses.

## Decode

A pure-stdlib strict PNG decoder in `scripts/tless.py` does the following:
- checks the signature, every chunk CRC, IHDR, contiguous IDAT, a complete zlib
  stream and IEND
- rejects any critical chunk other than IHDR/IDAT/IEND
- reverses all five row filters (bpp 2)
- swaps the big-endian samples to little-endian

The probed T-LESS PNGs use the Sub filter on every row. `selftest` (run by
download, build and verify) round-trips a synthetic 16-bit PNG that uses all five
filters, checks that corrupt, interlaced and wrong-depth PNGs are rejected, and
builds a synthetic zip to test tail parsing, member extraction and CRC failure
detection.

Missing values: 0 means no measurement (invalid ToF return, occlusion, or no
registration onto the RGB grid). Zeros are kept in place. The zero fraction is
recorded per frame.

## Homogeneity

The 280 frames share one sensor (a single Kinect v2 unit), one registration grid
(720x540), one unit (0.1 mm, `depth_scale` constant), and one scene family (tabletop
clutter of the 30 T-LESS objects, camera about 0.5-1.2 m from the table). `cam_K`
has the same focal length (1076.74/1075.18) in every view. The principal point
changes from view to view (e.g. cx/cy 372.98/240.59 at view 0, 363.98/308.59 or
375.98/293.59 elsewhere, 368.98/307.59 at view 503), meaning the 720x540 window is
cropped per view from the registered Kinect v2 image. It is the same sensor and
pipeline.

Build and verify enforce a regime gate on every frame. At least 80% of the gaps
between consecutive distinct nonzero levels must be 10 or 11 codes, and the mean
of those small gaps must lie in 10.1..10.45.

## Observed value lattice (vs. `tum_rgbd_depth_u16`)

Probe of 3 frames (01/0000, 10/0252, 20/0468), decoded with this recipe's tool:

| frame | zero frac | nonzero range | distinct | values ≡0 mod 10 | level gaps 10/11 | step |
|---|---|---|---|---|---|---|
| 01/0000 | 0.0003 | 7000-8509 | 149 | 10.4% | 100% | 10.265 |
| 10/0252 | 0.019 | 6312-28498 | 620 | 9.9% | 91.4% | 10.269 |
| 20/0468 | 0.204 | 4864-29196 | 1319 | 9.9% | 98.7% | 10.267 |

The scout card described a "×10 (1 mm) lattice". That is not what the data shows:
only about 10% of values are multiples of 10, which is chance level. Instead the
distinct levels form a uniform quasi-lattice with a step of **~10.27 codes**: levels
go 7000, 7010, 7020, 7030, 7041, 7051, 7061, 7072, and so on. This is consistent with
integer-millimetre Kinect v2 depth rescaled by about 1.027 by the dataset's
calibration and registration, then stored at 0.1 mm. The step is constant across
the whole depth range.

Horizontal deltas between adjacent nonzero pixels show the same lattice. About 75-78%
are exactly 0 (registration upsampling produces horizontal runs). The nonzero deltas
cluster at ±10, ±11, ±20, ±21, ±31, ±41, ... (for example ±10 is 4.0-5.5% each and
±11 is 1.5-2.0% each in the three probe frames).

Realized over all 280 frames (`ingest_stats.json`):

- global zero fraction 0.048 (per frame 0.0-0.238)
- share of nonzero values divisible by 10: 0.097
- level-step estimate per frame 10.254-10.280; the share of level gaps equal to
  10 or 11 is at least 0.855 in every frame
- distinct values per frame 139-1639
- nonzero range 4,864-30,202, except for one 9-pixel (3x3) block of a single
  far value in each of three frames: 31,834 in 09/0432, 32,666 in 10/0432 and
  62,048 in 16/0000. These are native source pixels (presumably ToF artefacts
  enlarged by registration upsampling) and are kept as stored.
- horizontal deltas between nonzero pixels: 75.8% exactly 0, entropy 1.84 bits.
  Top nonzero deltas: -10 (4.7%), +10 (4.4%), ±11 (1.7/1.6%), ±21, ±20, ±31, ±41.
  Half of the nonzero deltas are divisible by 10, and 90% are ≡ 0, ±1 mod 10.
- PNG filters: the Sub filter on all 151,200 rows

TUM RGB-D (Kinect v1 structured light, scale 5000 per metre) is different. Its
levels come from disparity quantization, so the level spacing grows with depth
rather than staying constant. That is the expected behaviour of structured-light
sensors; this recipe did not re-measure it on TUM bytes. Whether the two are different on the
bytes is left to the Strict v2 gate. If it calls this recipe a clone of TUM, that
verdict should stand; the data should not be reshaped to escape it.

## Scripts

- `discover.sh`: re-derives `scripts/members.tsv` (metadata range requests only, ~1.6 MB)
- `download.sh`: fetches and validates the 300 pinned members; resumable (already
  valid files are skipped after a CRC check)
- `build.sh`: decodes the PNGs, writes samples, `samples.jsonl` and `ingest_stats.json`
- `verify.sh`: re-checks pins and `info.yml`, re-decodes every PNG and compares it
  byte for byte with the stored sample, checks index fields, sha256 uniqueness,
  recomputed stats, regime gates, the exact directory contents, and the manifest totals
