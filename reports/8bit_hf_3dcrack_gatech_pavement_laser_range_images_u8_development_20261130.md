# 3DCrack pavement laser range image uint8 development

## Outcome

The judge accepted `hf_3dcrack_gatech_pavement_laser_range_images_u8`. It is the full 3DCrack v1 population of 512x624 8-bit pavement range images. They come from the Georgia Tech Smart City Infrastructure (SCI) Group's vehicle-mounted dual 3D line-laser survey system, and each image becomes one sample.

This is the corpus's first 8-bit surface-height raster and its first vehicle-borne pavement profilometry source. Surface-height maps already exist at other widths: `contact_engineering_nanoscope_afm_height_codes_i16` and `contact_engineering_bjp_in625_wyko_opd_height_f32`. Depth maps exist too (`tum_rgbd_depth_u16`, `diode_val_laser_depth_f32`), so the novelty is a new source and instrument, not a new modality. Measured breadth is OK: the nearest family is `bbbc030_cho_dic_images_u8` at feature distance 0.0834 with compression loss 0.013.

## Source and rights

- Source: Hugging Face `THiNK327/3DCrack`, pinned revision `954cbf1c226c00f58f5a3b52fe532e0a982793c5`
- Archive: `raw/3DCrack_v1.zip`, 238,011,522 bytes
  - MD5 `62188344ebdb4a4fef2618de9471df50`, the value published on the card for the IEEE DataPort and Zenodo releases
  - SHA-256 `cf155a803d66b62871b301f3f1b2ae5bc194d81d02d5c0be6ea2099d2b5fcf3c`, the HF LFS oid
- Dataset card: `README.md`, 5,474 bytes, SHA-256 `776305c4d8157ff254d2ab09a8c6580142d62e663712954d7a631f922831038a`
- License: CC BY 4.0
  - The card's front matter says `license: cc-by-4.0`, and its `## License` section names CC BY 4.0, "Copyright (C) 2026 The Authors".
  - The card describes the zip as the original archive "provided unchanged".
  - The uploader THiNK327 is Haolin Wang, one of the six authors, in the GeorgiaTech HF organisation.
  - IEEE DataPort (doi:10.21227/2etq-xh36) lists the same authors under CC BY 4.0.
- Attribution: cite doi:10.21227/2etq-xh36 and arXiv:2508.10256.

## Shape and conversion

The paper (arXiv:2508.10256 §4.2) describes how the images were made:
- The Georgia Tech Sensing Vehicle's dual 3D line lasers capture a 4 m swath as dense 1,000 x 2,080 point clouds at 1 mm resolution with 0.5 mm height precision.
- Height is rectified with Gaussian high-pass filtering and rescaled to 8-bit grayscale; darker values are depressions.
- Images are 512x624 at 4 mm/pixel, from SR 275, US 80 and I-16 in Georgia, on flexible and concrete pavement.

This 8-bit range image is the only published product. The recipe takes every `3DCrack_v1/{Test,Train,Val}/img/sample_NNNNNN.png` member and decodes it as follows:
- A strict pure-stdlib decoder accepts only 512x624, bit depth 8, colour type 0, non-interlaced files, with valid CRCs.
- It inflates the IDAT data, undoes the scanline filters (filter 1 throughout), and writes the 624 rows top row first as raw uint8.
- Nothing is rescaled, cropped or remapped.

Two published members are byte-identical copies of images in another split and are dropped (the first copy is kept): `Train/sample_000131` = `Test/sample_000131`, and `Val/sample_000130` = `Train/sample_000130`.

Not emitted: `anno/` binary masks, CVM centreline GeoJSON, `histograms/`, `vis_cvm.py`.

## Accepted output

- Source image members: 1,634
- Byte-identical cross-split copies dropped: 2
- Primary samples: 1,632 (Test 250, Train 1,138, Val 244), including 382 crack-free images
- Sample shape: [624, 512] uint8, 319,488 values per sample
- Primary values and bytes: 521,404,416
- Distinct levels per image: minimum 53, median 161
- Largest single-value share in any image: 24.3 %
- Mode value: 126 in 1,301 images, 127 in 306 images
- Images reaching 0: 673 (at most 5.68 % of an image). Images reaching 255: 85 (at most 0.40 %).
- Aggregate SHA-256: `92e6ff31cb08540be9851df370c1028be656b8a4ac3055a4be96a1d749d91f24`

## Judge checks

- `gate.py staging/hf_3dcrack_gatech_pavement_laser_range_images_u8`: PASS with no warnings.
- `verify.sh`, run by the judge: exit 0. It re-derived all 1,632 samples with independent code and reproduced the pinned aggregate:
  - a manual zip walk with raw inflate and CRC-32 checks
  - a separate PNG walker and unfilter
  - a byte comparison of every sample
  - a full recomputation of the index
- Driver download log: `checksums_ok` for MD5 and SHA-256, and `zip_check=ok img_members=1634 cvm_members=1252`.
- `build.sh` reads only local files. The scripts contain no credentials.
- Bytes, inspected with stdlib Python over all samples:
  - The judge's own zipfile+zlib decode of Val/000788, Train/001195 and Test/000002 matches the samples byte for byte. The PNGs contain only IHDR, IDAT and IEND chunks.
  - Values are smooth local relief centred at 126. Standard deviation is 2.3-36 (median 8). Crack-free images are tighter (median sd 5.1) than cracked ones (8.9), which points to a fixed gain rather than per-image contrast stretching.
  - Histograms have no comb gaps (even-value share 0.49-0.525).
  - Zeros cluster spatially (crack grooves, joints, edge dropout) and never dominate an image.
- Duplicate scan:
  - No two images share an identical 512-byte row, forward or reversed, so there are no overlapping crops and no flipped or rotated copies.
  - The four stems that appear in two splits (000450, 000461, 000462, 000464) differ by a mean absolute difference of 7-9 levels with no flip or vertical-shift alignment, so they are different images.
- Rights:
  - The judge read the pinned card text, which is CC BY 4.0.
  - The HF API shows the repo is public and ungated, and that THiNK327 is Haolin Wang, a listed author, in the GeorgiaTech org.
  - The IEEE DataPort page lists CC BY 4.0. Zenodo returned 403 to the proxy.
- Novelty:
  - `novelty.py --url` (HF dataset, DOI, Zenodo record) and `--terms` (3DCrack, pavement, range image, LCMS, line laser, crack, roadway) matched only this recipe and its ledger row; the other term hits were unrelated.
  - `--type surface_topography_height_map` returns only the AFM i16 and Wyko f32 families.
  - There is no 8-bit depth, range or pavement raster in `datasets/` or downstream.

## Known residuals

- Two texture regimes split by stem number. Stems 1-792 (796 images, 93 % cracked) have mean |horizontal diff| of about 3-5 levels and lag-1 autocorrelation of about 0.82. Stems 793-1628 (836 images, 61 % cracked) have mean |diff| of about 1.2 and autocorrelation of about 0.94, with mode always 126.
- The autocorrelation decays smoothly in both regimes, with no interpolation artifacts. Lattice, centre and value range are shared. Coarse, high-amplitude texture against fine, low-amplitude texture matches the paper's mix of flexible and concrete pavement over three routes under one sensor and one 8-bit encoding. This is recorded as content variation, not a mix of units or scales.
- No millimetre-per-level scale is published, so values are ordinal relative-height levels. The README's "per-image normalised" wording is a conjecture; the paper says Gaussian high-pass rectification and then an 8-bit rescale.
- The source does not say whether the 624-row axis is the driving direction.
