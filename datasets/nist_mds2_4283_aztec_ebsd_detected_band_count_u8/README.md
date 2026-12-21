# NIST mds2-4283 AZtec EBSD per-pixel band count (uint8)

Source: NIST Public Data Repository record
[mds2-4283](https://data.nist.gov/od/id/mds2-4283), *EBSD Maps of Metallic
Samples with Varying Exposure Times* (Gerlt, Benzing, Fried, Weeks, Hrabe;
doi:10.18434/mds2-4283, v1.0.0). License: NIST open license
(<https://www.nist.gov/open/license>, 17 U.S.C. §105 US-Government work),
declared in the RMM record.

## What is collected

One sample per standard EBSD map: the native `uint8` dataset
`/1/EBSD/Data/Bands` of the Oxford AZtec `.h5oina` file, copied unchanged in
stored row-major order (`[y_cells][x_cells]`, X fastest).

`Bands` is the number of Kikuchi bands AZtec's Hough band detector matched in
the indexing solution of that pixel's pattern. In all 44 maps the values
are `0` (no solution; this coincides exactly with `Phase == 0` and with the
header `Hit Rate`) or `6..11`, where 11 is the header's
`Number Bands Detected` (the band cap set in the detector settings). The only
exception is 6 isolated pixels with value `5` across the whole set.
Overall histogram of the 28,884,796 values: 0: 9,541,925; 5: 6;
6: 2,125,806; 7: 3,161,881; 8: 3,976,952; 9: 4,639,810; 10: 3,923,554;
11: 1,514,862.

| specimen | maps | dims (x × y) | values per map |
|---|---|---|---|
| IN718 (L-PBF, fcc Ni) | 12 (T1–T12) | 983 × 676 | 664,508 |
| M789 (L-PBF maraging steel, bcc Fe) | 10 (T1–T10) | 983 × 676 | 664,508 |
| Ti64 (L-PBF + HIP, hcp Ti) | 10 (T1–T10) | 976 × 671 | 654,896 |
| SS304 (rolled, fcc + bcc Fe) | 12 (T1–T12) | 967 × 665 | 643,055 |

Total: 44 samples, 28,884,796 bytes. Download: 44 files, 755,005,722 bytes.
The 4 HREBSD files (12.9–35.4 GB, with patterns) are excluded. They duplicate
the longest-exposure maps.

## Population and homogeneity

All maps come from one detector (Symmetry S3), one software build (AZtec
6.2.9274.7) and fixed beam and indexing settings (30 kV, 6.4 nA, Speed 4
156×128 patterns, Refined Accuracy). On purpose, the **same region of each
specimen is mapped 10–12 times** with logarithmically increasing camera
exposure, from under 10% indexing success up to the predicted maximum.
Exposure time is the only experimental variable. All exposures are kept as
the natural population. The maps of one specimen therefore share the
microstructure but differ in pattern quality: short exposures are mostly 0,
long exposures are mostly 8–11.

Fill: the shortest exposures are mostly zeros. Five maps have one value
≥ 80%, always 0: IN718_T1 95.1%, M789_T1 96.4%, M789_T2 86.2%, Ti64_T1 84.7%
and SS304_T1 97.1%. They are kept: they are the low end of the exposure
sweep, and every one still holds 2.9–15% indexed pixels with 5–6 distinct
counts. Mid and long exposures are spread over
0, 6–11 (probe: Ti64_T5 46% zeros; IN718_T12 1.3% zeros with mode 10 at
37%; M789_T10 6.8% zeros with mode 10 at 29%). Build prints and records the
per-map histograms in `filtered/<id>/map_report.jsonl`.

## Scripts

- `download.sh`: fetches `README.md` and the 44 maps listed in `maps.tsv`
  (resumable curl into `.part`). It accepts a file only on a matching
  size, sha256 and HDF5 signature. The per-file `*.sha256` sidecars upstream
  are stale for 37 of the 44 files, so the RMM record checksums are used. They
  were confirmed by hashing a full download of `M789_T1_3563fps.h5oina`.
- `build.sh`: runs `scripts/selftest.py` (synthetic HDF5 files with the
  probed structure, plus negative cases), then `scripts/build_bands.py`.
  Per map it checks:
  - X/Y Cells against the README dimensions
  - that Bands is uint8 of shape (X·Y,)
  - that values do not exceed the cap
  - that Bands==0 exactly where Phase==0
  - that Hit Rate equals the non-zero fraction
  - that the stored X/Y coordinates are row-major
  - that the map is not degenerate (≥ 2 distinct values, ≥ 0.5% non-zero)
- `verify.sh`: `scripts/verify_bands.py`. It re-hashes the downloads, walks
  the Bands chunk index and inflates every chunk with zlib directly,
  comparing it byte for byte with the sample. It also recomputes statistics,
  re-applies the content policy, and checks the index, floors, cap and
  manifest totals.

`scripts/h5oina.py` is copied from the accepted
`nist_mds2_3631_srm2135c_stem_edx_spectrum_image_counts_u8` reader (superblock
v0, symbol-table groups, v1 object headers, chunked deflate). It adds a
little-endian float datatype for scalar header reads.

## Novelty

There is no existing family for the EBSD band-count quantity. The nearest
8-bit EBSD families are:
- Band Contrast/Band Slope pattern-quality images
  (`zenodo_nakhlite_ebsd_band_contrast_slope_u8`)
- raw Kikuchi patterns (`zenodo_nordif_ebsd_kikuchi_patterns_u8`)
- an EMsoft orientation-similarity map
  (`nist_ambench2022_in625_ebsd_dictionary_osm_u8`)

The NIST AM Bench .ctf recipes do have a "Bands" column, but EMsoft writes the
pattern index there and those recipes do not emit it.

Strict v2 (`tools/autocollect/zlsim.py gate`, 2026-12-21) gives verdict OK
with no redundant series. The nearest family is `total_cloud_cover_okta_u8`
(fdist 0.331, d_bf 0.128, c_top3 0.213). Next come CMS `genPartFlav` flags
(0.342) and `request_key_size_u8` (0.342; d_bf 0.048 and c_top3 0.050 are
under the thresholds, but fdist is not). The best depth-3 ratio is 3.52
(`zl.tokenize_numeric`), and the production gap is +0.21%.
