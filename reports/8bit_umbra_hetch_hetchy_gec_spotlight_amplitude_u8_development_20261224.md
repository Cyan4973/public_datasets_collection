# Umbra Hetch Hetchy GEC spotlight amplitude uint8 development

## Outcome

Accepted `umbra_hetch_hetchy_gec_spotlight_amplitude_u8`: 14 complete Umbra Open Data X-band VV spotlight **GEC** (Geocoded Ellipsoid Corrected) detected-amplitude images of Hetch Hetchy Reservoir in Yosemite, collected July–November 2023 by Umbra-04, -05 and -06 (product SKU UMB-SPOTLIGHT-50-1). Each sample is one collect's full-resolution raster as Umbra stores it: single-band uint8.

This family is separate from the accepted `umbra_spotlight_sicd_complex_slc_f32`:

| | This recipe | `umbra_spotlight_sicd_complex_slc_f32` |
|---|---|---|
| Product file | `*_GEC.tif` | SICD NITF |
| Quantity | detected, geocoded, 8-bit display-scaled amplitude | complex single-look I/Q, float32 |
| Collects | Hetch Hetchy only | other sites, none at Hetch Hetchy |

No source object is shared between the two. The local u8 SAR neighbours are Magellan F-MIDR and Cassini BIDR sigma0, both dB-law planetary mosaics. The downstream u8 corpus has no SAR family.

Novelty label: `new_content_same_modality`, lowered from the card's `new_source`. Both u8 SAR backscatter imagery and the Umbra source already exist locally.

## Source and rights

- **Source:** AWS Open Data bucket `s3://umbra-open-data-catalog` (us-west-2, anonymous HTTPS, not requester-pays), prefix `sar-data/tasks/Hetch Hetchy Reservoir/`.
- **Listing (2026-12-24):** 1,084 keys, 201 `*_GEC.tif`, 47 of them from 2023 collects. All 47 have the same layout: classic little-endian TIFF, Compression 1, 8-bit, 1 sample, 512×512 tiles.
- **Pinned plan:** `sources.tsv`, SHA-256 `f06d5233cd41d852a760932c062c233352df80c0c20fbd8d3e3c97d063ce730a`. It covers 14 objects totalling 1,095,060,408 bytes, with exact sizes, 8 MiB multipart ETags, dimensions and tile counts.
- **Licence:** CC BY 4.0. The AWS Open Data registry entry `umbra-open-data.yaml` says: "All data is provided with a Creative Commons License (CC by 4.0 …)". Its resource for `arn:aws:s3:::umbra-open-data-catalog` is described as "Umbra Spotlight collects including GEC, SICD, SIDD, CPHD data and metadata", with `RequesterPays: False`. Credit Umbra and keep the collect identifiers.

## Shape and conversion

- **Natural record:** one GEC GeoTIFF, i.e. one spotlight collect.
- **What is read:** only IFD0 (full resolution). The 4–5 GDAL overview IFDs are ignored.
- **Assembly:** 512×512 tiles are assembled row-major, and the padding beyond ImageWidth and ImageLength is cropped. No scaling, resampling or tiling.
- **Grid:** a UTM 11N grid rotated to the collect geometry through ModelTransformationTag, about 0.54 m pixels. As a result there are no fill corners or nodata margins.
- **Value 0:** there is no GDAL_NODATA tag. 0 is kept as stored; it is the clipped darkest bin (calm water, radar shadow, speckle troughs).
- **Policy checks:** build and verify both fail a sample on any of: more than 35% zeros, one value above 35%, fewer than 128 distinct values, or a mean outside [20, 100]. Verify also fails on H0 below 4 bits, repeated rows, or a spread of more than 2.5× between scene means.
- **Selection:** the 2023 GECs of at most 90,000,000 bytes, ordered by size then name. The 1 GB cap rules out all 47; the next size class is 107 MB. The 2024+ LZW processor-4.x GECs are excluded because they use a different scaling regime.

## Accepted output

- **Samples:** 14 (Umbra-04 ×5, Umbra-05 ×7, Umbra-06 ×2)
- **Primary values and bytes:** 762,840,664
- **Sample size:** min 39,759,330 values (6306×6305), median 53,572,305.5, max 67,092,481 (8191×8191)
- **Download:** 1,095,061,416 bytes on disk. The builder's summary figure of 1.86 GB is wrong.
- **Per-sample statistics:**

| Statistic | Range across the 14 samples |
|---|---|
| Distinct values | all 256 in every sample |
| Entropy H0 | 6.85–7.10 bits |
| Mean | 50.93–56.03 |
| Median | 46–49 |
| Zero fraction | 0.94–9.00% |
| Most common non-zero value | 21–50 |
| Share of value 255 | ≤ 1.03e-4 |

- **Strict v2 (driver):** verdict OK, best_bf 1.416 (top op `zl.sparse_num`), gap_pct 0.02. The nearest family is the local Healy EM122 beam-quality u8 at fdist 0.115, but d_bf and c_top3 are both 0.232, so it is not a clone. There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I re-ran it myself and it passed (`verify ok samples=14 total_bytes=762840664`). verify.py is an independent TIFF reader using per-row seeks; it byte-compares every sample. build.sh reads only local files.
- **Plan checksum:** recomputed the SHA-256 of `sources.tsv` and it matches the manifest. The download log shows size, ETag, layout and dimension validation for every object.
- **TIFF tags:** dumped IFD0 tags of all 14 downloads. They are identical apart from the geotransform, and none declares nodata or compression.
- **Bytes:** inspected five samples in detail and computed histograms and percentiles on all 14 (from `/tmp/autocollect/<id>/`). The data is real speckle imagery. Zeros are scattered short runs inside dark water, with no margins. Histogram shape varies continuously between scenes, and medians pinned at 46–49 point to one per-scene normalisation, not mixed regimes.
- **Tile assembly:** checked independently. The mean pixel difference across tile seams equals the difference inside tiles (for example 10.12 vs 9.99 by row and 9.24 vs 9.15 by column in sample 01), which rules out misordered or padded tiles.
- **Licence:** fetched the AWS registry YAML myself. It names GEC files in this bucket under CC BY 4.0, not requester-pays. No credentials appear in any script.
- **Novelty:** `novelty.py --url` crashes on an unrelated recipe URL (ValueError: Invalid IPv6 URL, a tool bug). I worked around it with a term search and grep. The only Umbra family is the SICD f32 recipe, with different files and sites. `--type sar_backscatter` shows only Magellan and Cassini at u8, and downstream `transformer/source_data/u8` has no SAR.
- **Pre-gate cache file:** the author phase's cache file `.data/strict_v2/candidates/8/local__umbra_gec_pregate_probe__…json` is harmless. `strict_v2.adopt` only moves profiles whose `dataset_id` matches the accepted recipe into the comparison library.
- **Caveats recorded:**
  - Scene content is a single site (one 2023 time series).
  - 14 samples is below the soft target of ~20. The 1 GB cap sets that limit, not the source.
  - The card's "0 = outside-footprint nodata" was wrong; the manifest correctly describes 0 as a clipped dark bin.
