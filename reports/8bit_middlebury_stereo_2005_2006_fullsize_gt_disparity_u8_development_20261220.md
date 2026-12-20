# Middlebury 2005/2006 full-size ground-truth disparity uint8 development

## Outcome

Accepted `middlebury_stereo_2005_2006_fullsize_gt_disparity_u8`. It holds every publicly released full-size ground-truth disparity map of the Middlebury 2005 and 2006 stereo datasets, both reference views (`disp1`, `disp5`), as native 8-bit integer-pixel disparity rasters.

This is the first stereo-disparity family in the corpus. Dense depth maps already exist locally at other widths: `tum_rgbd_depth_u16`, `cvut_tless_kinect2_tof_depth_frames_u16` and `diode_val_laser_depth_f32`. At 8 bits there is a pavement laser range image, `hf_3dcrack_gatech_pavement_laser_range_images_u8`. The novelty is therefore a new quantity (pixel disparity, i.e. inverse depth on an integer lattice) from a new source, not a new modality.

## Source and rights

- Source: Middlebury College stereo vision page, https://vision.middlebury.edu/stereo/data/, directories `scenes2005/FullSize/<scene>/` and `scenes2006/FullSize/<scene>/`.
- Files: 54 `disp{1,5}.png` (4,965,749 B) and 27 auxiliary `dmin.txt` (111 B). Each file's size and sha256 are pinned in `scripts/resources.tsv`.
- Rights: an explicit rightsholder grant on the main data page: "We grant permission to use and publish all images and disparity maps on this website. However, if you use our datasets, we request that you cite the appropriate paper(s): ... [3] or [4] for the 2005 and 2006 datasets".
  - It is recorded as `LicenseRef-Middlebury-Stereo-Permission`.
  - No non-commercial or no-derivatives restriction is stated.
  - download.sh re-checks that the sentence is still published.
- Citation: D. Scharstein and C. Pal, *Learning conditional random fields for stereo*, CVPR 2007; H. Hirschmüller and D. Scharstein, *Evaluation of cost functions for stereo matching*, CVPR 2007.

## Shape and conversion

Each natural record is one published full-size ground-truth disparity PNG for one scene and one reference view. The 2005 and 2006 pages both state that full-size disparities are stored "as is": intensity 60 means a disparity of 60 px, and intensity 0 means unknown.

The pure-stdlib decoder:
- checks the chunk CRCs and that IHDR is 8-bit / gray / non-interlaced;
- inflates the concatenated IDAT;
- undoes all five scanline filters (the real files use all five);
- writes the raster row-major as raw uint8, with no rescaling.

0 is kept in place as the documented missing code (`missing_value_code = 0`, with `zero_count` per index row). The per-scene `dmin.txt` crop offset (196–300 px; true disparity = value + dmin) appears only in the index as `dmin_offset_px` and is never applied.

Several sets are excluded because each uses a different disparity lattice or encoding:
- HalfSize and ThirdSize (÷2, ÷3);
- 2001 (×8) and 2003 (×4);
- 2014 and 2021 (subpixel PFM).

Computer, Drumsticks and Dwarves (2005) have withheld ground truth and are not listed.

## Accepted output

- Primary series: `middlebury_fullsize_gt_disparity_u8` (uint8, `native_numeric`)
- Samples: 54 (27 scenes × 2 views)
- Primary values / bytes: 78,827,760
- Minimum sample: 1,376,400 values
- Median sample: 1,449,660 values
- Maximum sample: 1,549,560 values
- Raster height 1110; widths 1240–1396
- Zero (unknown) values: 2,307,364 (2.93%); per map 0.01%–15.0%
- Nonzero range 1–232; 95–193 distinct values per map
- Aggregate decoded SHA-256 (index order): `1c8e56eff0d39f1a541c2e28339b130aa0d8f8ac28ddca2a6ce6f4b8023be987`
- Strict v2: STRONG.
  - Nearest family: `hf_fppmlbench_virtus_fringe_projection_images_u8`, fdist 0.279.
  - Depth-3 best_bf 19.52 (top op `zl.delta_int`).
  - Production gap −11.62%.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS with no warnings.
- `bash staging/<id>/verify.sh`: PASS.
  - selftest_ok: 126 synthetic round-trips over both decoders, plus 4 malformed inputs rejected.
  - verify_ok: 54 samples, 78,827,760 B, global zero fraction 0.0293.
- Third-party decode: all 54 source PNGs were decoded with ffmpeg (`-pix_fmt gray -f rawvideo`) and byte-compared with the stored samples: 54/54 identical.
- Value checks (stdlib Python):
  - 91–97% of horizontal neighbours among nonzero pixels are equal, and more than 99% differ by at most 1: piecewise-smooth surfaces with integer steps.
  - H0 is 5.1–7.1 bits; zlib ratio 0.037–0.100.
  - Values 1–10 are a negligible tail of about 330 pixels.
- View redundancy: joint LZMA of disp1+disp5 saves only 1.3–6.0%, against 0.1–1.1% for cross-scene controls. The two views are distinct records.
- Rights: the judge read the permission sentence on the cached and live data page. The scenes2005 and scenes2006 pages confirm the "as is" and 0 = unknown convention, the dmin semantics, and the withheld scenes.
- Novelty:
  - `novelty.py --terms disparity middlebury "stereo disparity" "structured light" scharstein` matched only this candidate's own staging recipe and ledger row.
  - `--type stereo_disparity_map`, `--instrument` and `--archive` return 0 matches.
  - `novelty.py --url` crashes on a malformed URL in another recipe ("Invalid IPv6 URL"), a tool bug. A manual grep for `middlebury` across `datasets/`, `attempts/`, `reports/`, `staging/` and the downstream trees found no matches.
- Scripts:
  - build.sh and verify.sh make no network calls, and the recipe contains no credentials.
  - download.sh uses curl with retries and validates each file's size, sha256 and PNG semantics.
  - `--max-time 600` applies only to files of about 100 KB.
- Cosmetic: the docstring in `png_gray8.py` refers to `verify_disp.py`, but the file is `verify_png.py`. This does not block acceptance.
