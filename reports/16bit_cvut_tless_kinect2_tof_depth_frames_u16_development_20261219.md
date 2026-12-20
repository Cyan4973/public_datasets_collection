# T-LESS v2 Kinect v2 time-of-flight depth uint16 development

## Outcome

Accepted `cvut_tless_kinect2_tof_depth_frames_u16`. It holds native 16-bit depth frames from the Microsoft Kinect v2 time-of-flight RGB-D sensor in the T-LESS v2 dataset (CTU Prague, Center for Machine Perception). The frames come from the 20 cluttered tabletop test scenes of texture-less industrial objects.

The closest local family is `tum_rgbd_depth_u16`: Kinect v1 structured light, 1/5000 m per code. This recipe differs in sensor physics (continuous-wave ToF), unit (0.1 mm), and value lattice: a constant ~10.27-code step between distinct levels. Strict v2 measured it STRONG. The nearest family is `cpk_2021_scan_angle_i16` at fdist 0.502, so TUM is farther. The production transformer gap is -17.1%. Novelty is labelled `new_source`, because 16-bit depth-camera frames already exist in the corpus.

## Source and rights

- Project: http://cmp.felk.cvut.cz/t-less/ (download page links http://ptak.felk.cvut.cz/darwin/t-less/v2/)
- Objects: `t-less_v2_test_kinect_01..20.zip` (v2, dated 2017-12-13). Per-zip Content-Length and ETag are pinned; the 20 zips total 6,842,094,810 bytes.
- License: CC BY 4.0. The project page says: "Please cite the following paper if you use the dataset. This work is licensed under Creative Commons Attribution 4.0 International." The BOP Hugging Face card `bop-benchmark/tless` gives `license: cc-by-4.0`.
- Citation: Hodan et al., *T-LESS: An RGB-D Dataset for 6D Pose Estimation of Texture-less Objects*, WACV 2017.
- No personal data (tabletop industrial objects), anonymous HTTP, no credentials.

## Shape and conversion

- Natural record: one complete Kinect v2 depth frame. It is a 720x540 16-bit grayscale PNG registered to the Kinect v2 RGB crop, so one sample holds 388,800 values (777,600 bytes).
- Selection: all 20 test scenes, views 0, 36, ..., 468 (14 per scene). The 504 views are 7 elevation rings of 72 azimuths, so each ring contributes two opposite azimuths.
- Acquisition: `discover.sh` range-fetches only each zip's EOCD and central directory, which pins 300 members in `scripts/members.tsv`. `download.sh` range-fetches only those members: 20 `info.yml` and 280 depth PNGs, 31,912,082 bytes. It requires HTTP 206, the exact Content-Range total and the pinned ETag. It then validates the local header, inflated size and CRC32.
- Decode: a strict pure-stdlib PNG decoder. It checks chunk CRCs and requires IHDR 16-bit / colour type 0 / non-interlaced, contiguous IDAT and a complete zlib stream. It reverses all five filters (every real row uses Sub) and swaps big-endian to little-endian. `info.yml` must give `depth_scale: 0.1` and `mode: 0` for every selected view.
- Missing values: native 0 = no measurement, kept in place.
- Source-side structure: the published depth is nearest-neighbour replicated onto the RGB grid (RGB fx ~1076 vs Kinect v2 depth fx ~365). Horizontal runs are almost all exact multiples of 3, which leaves about 240 effective columns. This comes from the dataset's own registration, and the recipe does not reshape it.

## Accepted output

- Primary series: `kinect2_tof_depth_u16` (uint16, little-endian, 2-D raster [540, 720])
- Samples: 280 (20 scenes x 14 views)
- Values: 108,864,000
- Bytes: 217,728,000
- Median sample: 388,800 values
- Global zero fraction: 0.048 (per frame 0.0-0.238)
- Nonzero range: 4,864-30,202, plus three native 3x3 far-value blocks (31,834 in 09/0432, 32,666 in 10/0432, 62,048 in 16/0000)
- Distinct values per frame: 139-1,639
- Level step per frame: 10.254-10.280; share of level gaps equal to 10 or 11 is at least 0.855 in every frame
- Horizontal deltas between nonzero pixels: 75.8% zero, entropy 1.84 bits; top nonzero deltas ±10, ±11, ±21, ±20, ±31
- Download kept on disk: ~43 MB

## Judge checks

- `python3 tools/autocollect/gate.py staging/cvut_tless_kinect2_tof_depth_frames_u16`: PASS, no warnings.
- `bash staging/cvut_tless_kinect2_tof_depth_frames_u16/verify.sh`, run by the judge: 280 frames re-decoded byte-identical to the stored samples; stats, gates and manifest totals re-checked.
- A separate minimal PNG decoder, written by the judge in `/tmp`, reproduced `16/0000` and `07/0324` byte for byte. It located the 62,048 block at rows 491-493, cols 509-511, next to zero holes, so the block is native.
- Byte inspection (array/struct) of 6+ frames: plausible depth range and per-frame percentiles, and the ~10.27 lattice confirmed. The card's "x10 lattice" claim is wrong, and the builder corrected it. The 4,864 near-range floor is a small spike only in low-elevation views. Run-length analysis shows the source-side 3x horizontal replication.
- Near-duplicate check: exact-equal pixel share 1-21% across view and scene pairs, and joint LZMA gain about 2.5%.
- Rights: fetched the project page (CC BY 4.0 rel=license), its download page (links these exact zips) and the HF card (cc-by-4.0). Credential grep of the recipe was clean.
- Novelty: `novelty.py --url/--terms` found no T-LESS, Kinect v2 or BOP material locally, in the registry, the ledger or downstream. The tool crashes on a malformed URL in some existing recipe, so the judge ran it through a `/tmp` wrapper that skips such URLs; this is a tooling bug to fix separately. `--type laser_range` lists `tum_rgbd_depth_u16` as the only 16-bit depth-camera family. Strict v2 (driver) reports STRONG, with no redundant series, no sibling clones and no fill or interleave warnings.
