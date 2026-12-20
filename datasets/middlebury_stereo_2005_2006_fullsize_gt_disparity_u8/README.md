# Middlebury Stereo 2005 + 2006 Full-Size Ground-Truth Disparity Maps (uint8)

Every public full-size ground-truth disparity map of the Middlebury 2005 and
2006 stereo datasets (Scharstein, Pal, Hirschmüller, Middlebury College). The
maps were acquired with structured light (Gray-code + sine patterns, the
Scharstein & Szeliski CVPR 2003 technique). Each sample is one complete
`disp1.png` or `disp5.png` decoded to a raw row-major `uint8` raster.

- Source: <https://vision.middlebury.edu/stereo/data/> (`scenes2005/`, `scenes2006/`)
- Scope: 2005 (Art, Books, Dolls, Laundry, Moebius, Reindeer) and 2006 (Aloe,
  Baby1-3, Bowling1-2, Cloth1-4, Flowerpots, Lampshade1-2, Midd1-2, Monopoly,
  Plastic, Rocks1-2, Wood1-2). That is 27 scenes × 2 reference views = **54
  maps, 78,827,760 values/bytes**. This is the entire documented FullSize
  ground-truth population of the two releases.
- Not included: Computer, Drumsticks and Dwarves (2005) have withheld ground
  truth (HTTP 404) and are left off the list.
- Shape: height 1110, width 1240–1396 depending on the scene. The per-sample
  `width`, `height` and `shape` are recorded in the index.
- Download: 54 PNGs (4,965,749 B) + 27 `dmin.txt` (111 B) + the license page
  (~5.7 KB). Every data file's size and sha256 is pinned in
  `scripts/resources.tsv`.

## Quantity and lattice

The official pages say: *"For the full-size images, disparities are
represented "as is", i.e., intensity 60 means the disparity is 60. The
exception is intensity 0, which means unknown disparity."*

So each value is the integer-pixel horizontal disparity between rectified
views 1 and 5. The `dmin.txt` offset (focal length 3740 px, baseline 160 mm)
converts it to true disparity: true disparity = value + dmin.
Observed per map:

- nonzero range 1–232, with 95–193 distinct values
- zero (unknown) fraction 0.01%–15.0% (Flowerpots is highest); overall 2.93%
- piecewise-smooth surfaces with integer steps

`dmin.txt` is auxiliary. Its value (196–300 px) is stored as `dmin_offset_px`
in each index row and in `filtered/.../ingest_stats.json`. It is **not**
applied to the samples and is not a sample series.

Excluded for homogeneity: the HalfSize/ThirdSize versions (values scaled ×½,
×⅓), the 2001 (×8) and 2003 (×4) sets, and the 2014/2021 sets (subpixel PFM).
Each has a different disparity lattice or encoding, so mixing them would make
an incoherent family. Views 1 and 5 are distinct natural records: different
viewpoints with different occlusion patterns. They are not interleaved
components.

## Missing values

0 is the source's documented unknown-disparity code. It is kept in place, with
nothing dropped or imputed. Every index row carries `missing_value_code = 0`
and that map's `zero_count`. build and verify both reject a map if:

- its zero fraction is above 0.25
- it has no nonzero pixels
- it has fewer than 60 distinct values
- its nonzero median falls outside 20–240

verify also requires an overall zero fraction in (0, 0.10).

## Decode

Pure standard-library Python, no numpy:

- `scripts/png_gray8.py` is the build decoder. It checks chunk CRCs and IHDR
  (bit depth 8, colour type 0, compression 0, filter 0, non-interlaced),
  requires an exact IEND, inflates the concatenated IDAT and undoes the five
  scanline filters (None/Sub/Up/Average/Paeth).
- `scripts/verify_png.py` is a separately written second decoder used by
  `verify.sh`. verify re-decodes every source PNG with it and byte-compares the
  result against the stored samples.
- `middlebury_disp.py selftest` runs before download, build and verify. It
  encodes synthetic PNGs with every filter type, single and mixed per row,
  several IDAT splits, and sizes from 1×1 to 64×40. It checks both decoders
  round-trip exactly, and that both reject a bad CRC, colour type 2, interlace
  1 and bit depth 16.
- The real files use all five filter types (row counts: Paeth 34,512, Up
  20,301, Sub 4,832, None 220, Average 75).

## Scripts

- `download.sh` runs the self-test and fetches the license page, requiring the
  permission sentence below to be present. It then fetches every file in
  `scripts/resources.tsv` with curl, rejects any size or sha256 mismatch, and
  semantically validates each file: a full PNG decode plus plausibility bands,
  and `dmin.txt` must be one integer in 150–350.
- `build.sh` works only from local files. It re-checks the sha256 values,
  decodes the maps, and writes
  `samples/<id>/middlebury_fullsize_gt_disparity_u8/scenes<set>_<scene>_disp<view>.u8`
  plus `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh` re-decodes independently and byte-compares. It also re-checks:
  - every index field (shape, value statistics, sha256 of source and sample)
  - that there are no duplicate samples
  - the missing-value bands
  - that the manifest `sample_count` and `total_size_bytes` match the output
- `discover.sh` is documentation only. It shows how the pins in
  `scripts/resources.tsv` were resolved by fetching every file into
  `/tmp/autocollect/<id>/discover` and printing size and sha256.

## License

Verbatim from <https://vision.middlebury.edu/stereo/data/> ("How to cite our
datasets"):

> We grant permission to use and publish all images and disparity maps on this
> website. However, if you use our datasets, we request that you cite the
> appropriate paper(s): [1] for the 2001 datasets, [2] for the 2003 datasets,
> [3] or [4] for the 2005 and 2006 datasets, and [5] for the 2014 and 2021
> datasets.

This is an explicit permission grant from the rightsholder, not a named SPDX
license. It states no non-commercial or no-derivatives restriction. Please
cite:

- [3] D. Scharstein and C. Pal. *Learning conditional random fields for
  stereo.* IEEE CVPR 2007, Minneapolis, MN, June 2007.
- [4] H. Hirschmüller and D. Scharstein. *Evaluation of cost functions for
  stereo matching.* IEEE CVPR 2007, Minneapolis, MN, June 2007.

The ground-truth technique comes from D. Scharstein and R. Szeliski,
*High-accuracy stereo depth maps using structured light*, CVPR 2003.

## Novelty and breadth notes

- `novelty.py --terms disparity middlebury "stereo disparity"` finds no
  recipe, registry or downstream match. The only hit is this candidate's own
  ledger row.
- No local family carries stereo disparity. The nearest modalities are laser
  or ToF depth (e.g. `tum_rgbd_depth_u16`, `cvut_tless_kinect2_tof_depth_frames_u16`,
  both 16-bit) and u8 surface-height rasters.
- An early Strict v2 probe (`zlsim.py gate` on scratch samples decoded from
  the pinned files) returned **STRONG**:
  - nearest family `hf_fppmlbench_virtus_fringe_projection_images_u8`,
    fdist 0.279
  - next: `noaa_goes_abi_flood_dcom_water_detection_u8`, fdist 0.281,
    d_bf 0.07, c_top3 0.18
  - production-model gap −11.6% (best_bf 19.5, prod 17.7)
  - no clones, fill warnings or interleave warnings
