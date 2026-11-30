# HydroSHEDS v1 30 arc-second flow accumulation uint32 development

## Outcome

Accepted `hydrosheds_v1_flow_accumulation_30s_u32`. The recipe collects HydroSHEDS v1 flow accumulation (ACC) at 30 arc-seconds. For each cell of the conditioned SRTM-derived D8 drainage grid, ACC is the number of cells draining through it, the cell itself included. The producer stores it natively as uint32. There is one sample per core continental raster, six in total.

There is no hydrography or drainage-network raster anywhere in the local corpus, the registry or the downstream corpus. The nearest raster family is DEM elevation (int16), a different quantity and a different file. Novelty: `new_quantity` within the geospatial-raster modality. Measured breadth: `OK` (nearest family downstream `gdelt_nummentions`, distance 0.072, loss 0.023).

## Source and rights

- Source: the official HydroSHEDS server (Backblaze B2 bucket `hydrosheds-v1-acc`, uploaded 2022-04-11). URL pattern: `https://data.hydrosheds.org/file/hydrosheds-v1-acc/hyd_<region>_acc_30s.zip`
- Download: 6 zips, 146,276,359 bytes. Each zip's size, Backblaze SHA-1, member CRC32 and GeoTIFF layout are pinned; the zip SHA-256 values are recorded in the manifest.

| region | zip bytes | zip sha256 |
|---|---:|---|
| af | 32,036,819 | `7235c1c2b4daae6eb5b03a76470a028e21913acd2c0159f9263401c7cf185368` |
| as | 26,953,393 | `ff2546d41b0f4e0dd5d418e68355debe91aa1676b3b29b210bf1b02cf1650683` |
| au | 14,876,849 | `de11464d82d5d838d8c757ae39863982628d62c952a00c810d7f549e457f68af` |
| eu | 29,417,889 | `8602b2797f233becd6b78ceac16ef4959a5592086e63af28cbf89cfe7cb7e382` |
| na | 23,043,980 | `2a4942c0889bee479e260a2826974e760c477941e3a761c36ad5c0474db65fbb` |
| sa | 19,947,429 | `141d51f7981d9dd4c95db785d9ceaf6d61693ebff263b98902209385f784ba71` |

- License: the HydroSHEDS version 1 License Agreement (WWF), in Appendix A of TechDoc v1.4 (PDF sha256 `66d20ae9365c9c4a410a5af4bd27954ae6a736dce8f45f2fd1475f0fdfa407e4`; an identical copy ships in every zip).
  - §7.1: "All core data of HydroSHEDS version 1 ... are free for non-commercial and commercial use."
  - Exhibit A, Table 1, row 4 lists "Flow accumulation (ACC, ACA) | 1.0, 1.1 | Raster | 3 sec, 15 sec, 30 sec", so the exact layer is covered.
- Restrictions:
  - §2.1.2: "In no event shall Licensee license or distribute the Licensed Materials as a stand-alone product."
  - §2.1.3: the licensee must protect against unauthorized copying and distribution.
  - §2.2 and Exhibit B: a required WWF attribution statement.
  - §7.2: requested citation, Lehner, Verdin & Jarvis (2008), Eos 89(10): 93-94.
- There is no non-commercial clause, no ML-training prohibition and no login.
- Precedent: the accepted Citi Bike recipes. Their Data License Agreement §2(b) likewise forbids distributing the data "as a stand-alone dataset".
- Consequence for downstream: the repository stores only the recipe. Decoded samples are internal training material and must not be published as a stand-alone dataset. Keep the Exhibit B attribution with any derived product.

## Shape and conversion

- Natural record: one continental GeoTIFF `hyd_<region>_acc_30s.tif`, stored uncompressed inside each zip. The source has no finer record at this product and resolution, and the rasters are not tiled into smaller samples (collect, don't prepare).
- Decode: classic little-endian TIFF, BitsPerSample 32, SampleFormat 1, 128x128 tiles, LZW, predictor 1. Every tile decodes to exactly 65,536 bytes. Edge-tile padding (zeros) is cropped.
- Missing-value policy: cells equal to GDAL_NODATA 4294967295 (ocean or outside the region mask) are dropped. That is 327,627,673 of 488,764,800 raster cells (67.0%). All other cells are kept in raster row-major order with their values unchanged. Keeping the fill would mean about 1.96 GB, mostly one constant, over the 1 GB cap. The cost is that each sample is a 1-D stream without a fixed row stride.
- Excluded: ar, si and gr, kept out to leave headroom under the cap. The 15 s and 3 s ACC, ACA, and the DIR, CON and DEM layers are also excluded.
- Homogeneity: one product, resolution, unit (cell count), storage type and generation process. Above 60N, eu and na contain the producer's seamless SRTM/HYDRO1k blend, which is part of the same published product.

## Accepted output

- Primary samples: 6
- Primary values: 161,137,127
- Primary bytes: 644,548,508
- Median sample: 27,969,985 values
- Minimum / maximum sample: 14,066,119 (au) / 36,805,018 (af) values
- Global value range: 1 to 6,965,746. No value is at or above 2^24 (the top byte is always zero), and 0.188% of values are above 65535.

| region | raster | valid cells | nodata cells | max | > 65535 | distinct | value = 1 | sample sha256 |
|---|---|---:|---:|---:|---:|---:|---:|---|
| af | 8880x8760 | 36,805,018 | 40,983,782 | 4,337,959 | 63,770 | 112,785 | 52.1% | `40f9fc54964c02a24ba3b0eb52475baf409c2ce2353603fb1bb3ac8759a33d16` |
| as | 11400x6840 | 30,269,829 | 47,706,171 | 3,588,262 | 68,754 | 115,167 | 51.8% | see index |
| au | 10320x9720 | 14,066,119 | 86,244,281 | 1,058,914 | 10,394 | 46,312 | 51.7% | see index |
| eu | 11400x8640 | 31,985,951 | 66,510,049 | 2,931,599 | 53,111 | 101,150 | 48.8% | see index |
| na | 10320x6960 | 25,670,141 | 46,157,059 | 4,898,514 | 54,682 | 101,372 | 51.7% | see index |
| sa | 7320x8520 | 22,340,069 | 40,026,331 | 6,965,746 | 51,722 | 97,780 | 52.8% | `cdb0e8f3b0180dcaa7f40d07f1b8caed2189d8bcc2b3598d9d61942c1911bf59` |

The local build and the independent byte-for-byte verification both completed successfully against the pinned archives.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** re-run by the judge (25.6 s). Self-tests pass, and all six regions re-derive byte-for-byte with the verifier's independent ZIP central-directory walk, IFD reader and chain-walk LZW. All count, sentinel, range, distinct-value, dominance, index, sha256 and manifest-total checks pass.
- **Bytes:** inspected on af, sa and au with `array`/`struct`. The distribution follows a power law (P(1) about 0.52, P(2) about 0.13, smooth bit-length decay to 23 bits). Byte-lane entropies are 3.4 / 0.46 / 0.03 / 0.00 bits, and no 0xFFFFFFFF appears.
- **Semantics:** decoded tiles at river mouths with the verifier's LZW. Each region's maximum sits at its main outlet:
  - Amazon: 6,965,746 at -51.08, -0.67
  - Congo: 4,337,959 at 12.47, -6.08
  - Mississippi: 4,898,514 at -89.40, 29.35
  - Volga: 2,931,599 at 47.72, 45.60

  This matches the TechDoc (§5.4: counts start at 1; Amazon about 600 Mha).
- **No cross-sample duplication:** the four overlapping region bounding boxes (af/eu, as/eu, as/au, na/sa) were compared over 4,369 sampled tile pairs. 0 cells are valid in both rasters, so the regional masks are disjoint.
- **Rights:** read TechDoc §7.1 and Appendix A (§§1.4, 2.1.1-2.1.3, 2.2, 7, 10.7) plus Exhibits A and B, from the PDF inside the local zip. Fetched the Citi Bike Data License Agreement to confirm the precedent's stand-alone clause. No credentials in any script; no personal data.
- **Novelty:** `novelty.py --url` (bucket path and product page) and `--terms` matched only this candidate. The type, instrument and archive keys returned 0 matches each. The vocabulary has no hydrography type.
- **Reproducibility:** `build.sh` reads only `.data/downloads/<id>/`. Network I/O is curl in `download.sh` and in the documentation-only `discover.sh`.
- **Noted, not blocking:**
  - The effective range is under 24 bits; the type is still the producer's native uint32, and values genuinely exceed uint16 in every region.
  - Dropping nodata leaves a 1-D stream.
  - The license forbids stand-alone redistribution of decoded samples downstream.
