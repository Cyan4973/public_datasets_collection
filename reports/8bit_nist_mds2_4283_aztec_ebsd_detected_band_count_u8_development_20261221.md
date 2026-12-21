# NIST mds2-4283 AZtec EBSD detected-band-count uint8 development

## Outcome

Accepted `nist_mds2_4283_aztec_ebsd_detected_band_count_u8`. It holds the native uint8 `Bands` raster of every standard EBSD map in NIST record mds2-4283, *EBSD Maps of Metallic Samples with Varying Exposure Times* (Gerlt, Benzing, Fried, Weeks, Hrabe; doi:10.18434/mds2-4283, v1.0.0).

Per pixel, `Bands` is the number of Kikuchi bands that AZtec's Hough band detector matched in the indexing solution. It is 0 where AZtec found no solution, and 6..11 otherwise, where 11 is the header's `Number Bands Detected` cap. Six isolated pixels across the whole set hold 5.

This is a new quantity in the EBSD family. Existing local EBSD families are:
- Kikuchi patterns: `zenodo_nordif_ebsd_kikuchi_patterns_u8`, `zenodo_silicon_diffraction_tiff_u16`
- Band Contrast/Slope quality maps: `zenodo_nakhlite_ebsd_band_contrast_slope_u8`, which explicitly does not emit the .ctf `Bands` column
- EMsoft OSM: `nist_ambench2022_in625_ebsd_dictionary_osm_u8`
- Euler angles: `nist_ambench2022_in718_ebsd_euler_angles_f32`

None of them carries the band count.

## Source and rights

- Source: NIST Public Data Repository, record `ark:/88434/mds2-4283`, v1.0.0, modified 2026-11-04.
- Files: the 44 standard `.h5oina` maps (`IN718/`, `M789/`, `Ti64/`, `SS304/`), 755,005,722 bytes in total, plus `README.md` (10,254 bytes).
- Checksums: per-file sizes and sha256 are pinned from the RMM component checksums. The upstream `*.sha256` sidecars are stale for 37 files, and the RMM values were confirmed by full-file hashing.
- Excluded: the 4 HREBSD duplicates (12.9–35.4 GB each, with Kikuchi patterns). They repeat the longest-exposure maps.
- License: NIST open license (<https://www.nist.gov/open/license>), declared on the RMM record with `accessLevel: public`. Data created by NIST employees is not subject to US copyright under 17 U.S.C. §105, and modification and redistribution are allowed with NIST acknowledged. This is the same grant as the accepted `nist_mds2_3631` and `nist_ambench2022` recipes.

## Shape and conversion

- Natural record: one EBSD map, i.e. one specimen at one camera exposure.
- Population: each specimen's same region was mapped 10–12 times with logarithmically increasing exposure. The sweep runs from under 10% predicted indexing success up to the predicted maximum.
- Acquisition: one detector (Symmetry S3) and one software build (AZtec 6.2.9274.7), with fixed 30 kV / 6.4 nA / Speed 4 156×128 / Refined Accuracy settings. The Hough resolution is 30 and the cap is 11 in every map.
- Decode: a pure-stdlib HDF5 reader, adapted from the accepted `nist_mds2_3631` `edx_h5.py`, resolves `/1/EBSD/Data/Bands` and checks that it is uint8 of shape (X Cells·Y Cells,). It inflates the 32 deflate chunks, crops the padded last chunk, and writes the bytes unchanged in stored row-major `[y][x]` order. Row-major order is checked from the stored X/Y stage coordinates.
- Build-time checks, per map:
  - X/Y Cells match the README dimensions.
  - No value exceeds the cap.
  - Bands==0 exactly where Phase==0.
  - The header Hit Rate equals the non-zero fraction.
  - The map is not degenerate.
- Not emitted: Phase, Error, BC/BS, MAD, Euler and the coordinate arrays.

## Accepted output

- Series: `ebsd_detected_band_count_u8` (primary, native_numeric, uint8)
- Samples: 44. IN718 T1–T12 and M789 T1–T10 are 983×676 (664,508 values each), Ti64 T1–T10 are 976×671 (654,896) and SS304 T1–T12 are 967×665 (643,055).
- Primary values and bytes: 28,884,796
- Median sample: 659,702 values
- Overall histogram: 0: 9,541,925; 5: 6; 6: 2,125,806; 7: 3,161,881; 8: 3,976,952; 9: 4,639,810; 10: 3,923,554; 11: 1,514,862
- Fill: 5 maps have one value ≥ 80%, always 0: IN718_T1 95.1%, M789_T1 96.4%, M789_T2 86.2%, Ti64_T1 84.7%, SS304_T1 97.1%. They are the low end of the designed exposure sweep, and the overall zero share is 33%.
- Strict v2: OK.
  - Nearest family: `tr_ood:total_cloud_cover_okta_u8` (fdist 0.331, d_bf 0.128, c_top3 0.213).
  - Compression: best_bf 3.52 (`zl.tokenize_numeric`), production gap +0.21%.
  - No redundant series, no sibling clones, no interleave warnings.

## Judge checks

- `gate.py` PASS with no warnings. I ran `verify.sh` myself and it passed for all 44 maps: download re-hash, per-chunk zlib inflate compared byte for byte, and statistics, floors and manifest totals.
- **Decode cross-check without the recipe reader:** I brute-force scanned 6 source files for zlib streams. Every one of the 32 chunks of each sample matched a raw deflate stream in its source file. Chunk lengths are 20,766 for IN718/M789, 20,466 for Ti64 and 20,096 for SS304.
- **Row-major orientation:** spatial correlation at lag X (the pixel one row up) is the highest of the lags tested (0.19–0.55). It is lower at X±1 and about 0 at X+37 and at 500.
- **Not near-duplicates:** neighbouring exposures agree on only 33–37% of pixels.
- **Per-map report:** exposure rises monotonically within each specimen, and the header Hit Rate equals the indexed fraction to 3 decimals in all 44 maps.
- **Rights and scope:** I fetched the RMM record myself. The license is the NIST open license with accessLevel public. Its sizes and sha256 match all 44 rows of `maps.tsv`, and only the 4 HREBSD files are excluded. I read the license page. No credentials appear in any script, and build/verify use local files only.
- **Novelty:** `novelty.py --type/--instrument/--archive` gives 0 same-type and 0 same-instrument matches. I grepped the registry and `datasets/` for mds2-4283, h5oina and EBSD Bands; nothing emits a band count. `novelty.py --url` crashes on an unrelated bracketed recipe URL; that is a tool issue.
- **Non-blocking doc nit:** the manifest `conversion` text and the `h5oina.py` docstring say "20,766-element chunks" as if it held for every map. That is true only for IN718/M789. The bytes are unaffected, because verify checks the chunk tiling per file.
