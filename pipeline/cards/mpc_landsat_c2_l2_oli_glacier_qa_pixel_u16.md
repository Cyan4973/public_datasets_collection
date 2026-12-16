# Landsat 8/9 OLI-TIRS Collection 2 Level-2 CFMask Pixel Quality Bitfield Rasters (QA_PIXEL) over Glaciers and Ice Sheets (Greenland, Svalbard, Alaska, Patagonia, Karakoram, Iceland), Native UInt16 (Microsoft Planetary Computer)

- Candidate id: `mpc_landsat_c2_l2_oli_glacier_qa_pixel_u16`
- Width: uint16
- Quantity: USGS Collection 2 QA_PIXEL band: per-pixel 16-bit CFMask classification bitfield (fill, dilated cloud, cirrus, cloud, cloud shadow, snow/ice, clear, water bits plus 2-bit cloud/shadow/snow/cirrus confidence levels), the stored uint16 code per 30 m pixel
- Source: https://planetarycomputer.microsoft.com/dataset/landsat-c2-l2
- Resources: https://planetarycomputer.microsoft.com/api/stac/v1/collections/landsat-c2-l2, https://landsateuwest.blob.core.windows.net/landsat-c2/level-2/standard/oli-tirs/2024/009/012/LC08_L2SP_009012_20240730_20240807_02_T1/LC08_L2SP_009012_20240730_20240807_02_T1_QA_PIXEL.TIF, https://planetarycomputer.microsoft.com/api/sas/v1/token/landsateuwest/landsat-c2
- License: Public domain (USGS Landsat data policy)
- License evidence: https://registry.opendata.aws/usgs-landsat/
- License quote: There are no restrictions on Landsat data downloaded from the USGS; it can be used or redistributed as desired. We do request that you include a statement of the data source when citing, copying, or reprinting USGS Landsat data or images.
- Natural record: One complete Landsat WRS-2 scene QA_PIXEL raster (~7600-8600 x ~7700-8600 pixels, ~73M uint16 values), cropped to the image extent (tile padding removed)
- Estimated samples: 6
- Estimated primary values: 438,000,000
- Estimated download bytes: 18,000,000
- Estimated primary bytes: 876,000,000
- Decode path: STAC search (POST /api/stac/v1/search, collection landsat-c2-l2, platform landsat-8/9, eo:cloud_cover<15, region bbox + summer window) to pin 6 scene ids; anonymous SAS token from /api/sas/v1/token/landsateuwest/landsat-c2; curl QA_PIXEL COG. Parse TIFF IFD0 (stdlib struct): BitsPerSample 16, SampleFormat 1, Compression 8 (Deflate), Predictor 1, 256x256 tiles; zlib.decompress each tile, crop edge tiles to ImageWidth/ImageLength, emit little-endian uint16 raster. Same decoder family as accepted mpc_landsat_c2_l1_mss_dn_u8 (which rejects 16-bit; builder extends to 16-bit).
- Novelty kind: new_modality
- Measurement type: pixel_quality_bitmask
- Instrument line: Landsat 8/9 OLI-TIRS Collection 2 Level-2 CFMask QA_PIXEL
- Archive collection: planetarycomputer.microsoft.com/landsat-c2-l2
- Novelty evidence: novelty.py --url landsateuwest .../level-2/ --terms QA_PIXEL cfmask: only same-host match is mpc_landsat_c2_l1_mss_dn_u8 (Landsat-5 MSS L1 radiance DN, 8-bit, different product/sensor/files); no term matches anywhere. --type pixel_quality_bitmask: 0 members. No low-cardinality categorical/bitfield raster exists at 16 bits (segmentation_label_map at 16 is one MRC cryo-ET label volume; geo_product_raster at 16 is MODIS NDVI / SoilGrids continuous values).
- Homogeneity: One band (QA_PIXEL) of one product (Collection 2 Level-2 Science Product, CFMask algorithm) from one sensor family (OLI/TIRS on Landsat 8 and 9, identical QA definition), all scenes T1, summer acquisitions over glacierised terrain; reflectance/ST bands and QA_RADSAT not collected.
- Risks: Judge may consider bit-flag rasters 'proxy metadata' (criteria lists flags as proxies) even though the user priorities explicitly request mask/quality/flag regimes and this is the CFMask classification product itself. Natural records are ~146 MB, so the 1 GB cap limits the recipe to ~6 scenes (well under the ~20 soft target; cap-bound, not source-bound). Fill value 1 ~43% of a scene (below 80%). MPC requires a short-lived anonymous SAS token (no account). Landsat 8 vs 9 could be argued as two instruments - same QA spec; can restrict to Landsat 8 only.
- Probe evidence: STAC search returned scenes in 6 cryosphere regions with cloud<15% (e.g. LC08_L2SP_008011_20240621 0.3%, LC09_L2SP_214003_20240718 0.1%, LC08_L2SP_063018_20240419 0.1%, LC08_L2SP_230095_20240304 0.7%, LC08_L2SP_149035_20240921 1.3%, LC08_L2SP_217015_20240715 4.2%); Antarctic Peninsula had none. QA_PIXEL asset raster:bands data_type uint16, nodata 1, classification:bitfields documented. Decoded LC08_L2SP_009012_20240730 QA_PIXEL (2,486,034 bytes): IFD 8521x8581, 16-bit, Deflate, predictor 1, 256 tiles; 1156 tiles, 75.76M values incl. padding; 33 distinct codes; top 1 (32.3M fill), 55052 (26.0M), 22280 (10.7M), 0 (2.6M = tile padding), 21952, 23888, 21824, 23826, 24082, ..., 30048 (snow); zlib(6) ratio 97.

Proposed by the autocollect scout on 2026-12-15 (transcript `.data/pipeline/logs/scout_16bit/scout.20261215_224640_623380.jsonl`).
