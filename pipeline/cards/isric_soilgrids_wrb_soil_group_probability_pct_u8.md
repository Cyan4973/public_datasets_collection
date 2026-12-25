# ISRIC SoilGrids 2.0 WRB Reference Soil Group Membership Probabilities (2017 WRB model, 2023 low-latitude re-run; files.isric.org/soilgrids/latest/data/wrb, CC BY 4.0): Native UInt8 Per-Pixel Probability (integer percent 0-100, 255 = nodata) that the Soil Belongs to One WRB Reference Soil Group, 0.00208-deg (~250 m) WGS84 Grid, One Complete 4096x4096 Deflate GeoTIFF Tile of One Class Layer per Sample, About 45 (class, tile) Pairs Spread over the 30 Class Layers and Their 459 Land Tiles, UInt8

- Candidate id: `isric_soilgrids_wrb_soil_group_probability_pct_u8`
- Width: uint8
- Quantity: Model-predicted probability (%) of membership in a WRB Reference Soil Group (e.g. Cambisols, Ferralsols, Podzols, Cryosols), one class layer per sample
- Source: https://files.isric.org/soilgrids/latest/data/wrb/
- Resources: https://files.isric.org/soilgrids/latest/data/wrb/Cambisols.vrt, https://files.isric.org/soilgrids/latest/data/wrb/Cambisols/100.tif, https://files.isric.org/soilgrids/latest/data/wrb/00_README, https://www.isric.org/explore/soilgrids
- License: CC-BY-4.0
- License evidence: https://www.isric.org/explore/soilgrids
- License quote: 'The SoilGrids maps are publicly available on the SoilGrids website under the CC-BY 4.0 License.'
- Natural record: One complete published tile <Class>/<n>.tif (4096x4096 Byte, nodata 255) of one WRB class-probability layer, as referenced by <Class>.vrt (16,777,216 values)
- Estimated samples: 45
- Estimated primary values: 754,974,720
- Estimated download bytes: 135,000,000
- Estimated primary bytes: 754,974,720
- Decode path: Pure stdlib. Parse the per-class VRT XML (xml.etree) to list tile filenames and DstRect placement. Read the GeoTIFF IFD with struct: little-endian; W=H=4096; BitsPerSample 8; Compression 8 (Deflate); Predictor 1; strips of 2 rows (2048 StripOffsets/StripByteCounts); SampleFormat 1; GDAL_NODATA '255'. Inflate each strip with zlib, concatenate rows, write raw uint8. This probe decoded the first 750 strips (1,500 rows) of Cambisols/100.tif.
- Novelty kind: new_quantity
- Measurement type: soil_class_membership_probability_raster
- Instrument line: SoilGrids 2.0 WRB random-forest soil-class model (ISRIC)
- Archive collection: files.isric.org/soilgrids/latest/data/wrb
- Novelty evidence: novelty.py --terms soilgrids isric finds only isric_soilgrids_clay_i16 (accepted, 16-bit clay content from data/clay/) and the screened-out isric_soilgrids_wrb_most_probable_class_u8 (the categorical MostProbable map, rejected as a low-cardinality class map that compresses about 25x). The class-probability layers are different files (data/wrb/<Class>/), a different quantity (continuous integer-percent membership probability) and a different regime: smooth, bell-shaped, about 2.25x on land pixels. No soil-class probability type appears in novelty.py --vocabulary.
- Homogeneity: One quantity in one unit (integer percent probability, same random-forest model, same 0.00208-deg grid and nodata code) across all 30 WRB class layers. Each sample is one tile of one class. Do not mix in MostProbable (categorical) or other SoilGrids properties. Pick tiles at an even stride over each class's tile list (about 1-2 per class). Drop tiles that are under 30% valid or have one value covering 80% or more (e.g. Cryosols in the tropics, which is all 0), and record the drops.
- Risks: (a) Strict v2: this is a smooth modelled integer-percent raster. It may sit near accepted u8 percent/fraction rasters (DEA fractional cover, ESA-CCI permafrost fraction, CDL confidence, DWD soil-moisture nFK, HRRR TCDC). Run a 6-tile pre-gate first. (b) The screener noted the same SoilGrids archive already holds an accepted family (clay i16) and judged the MostProbable map crowded. This candidate differs in quantity and statistics, but the judge may still weigh archive repetition. (c) The 2023 re-run README describes WGS84 resampled layers (rasterXSize 172800 in the VRT), so these are resampled operational products, not the original Homolosine grid. Pin the 'latest' VRT contents and per-tile sizes, since 'latest' could change. (d) Rare low-probability classes give near-constant zero tiles; filter them as above.
- Probe evidence: Directory listing of files.isric.org/soilgrids/latest/data/wrb/ shows 30 class directories plus MostProbable and <Class>.vrt files. Cambisols/ lists 459 tiles. Cambisols.vrt: Byte, NoDataValue 255, 4096x4096 sources. Range GET of Cambisols/100.tif returned 206; full size 2,856,639 bytes. IFD: Deflate, Predictor 1, 2-row strips, uint8. The first 1,500 rows decoded: 95 distinct values, bell mode near 10%, tail to 100, 58% nodata, zlib 4.5x overall and 2.25x on land pixels. Horizontal neighbour equality is about 35%, i.e. no block replication. Total probe transfer about 1.6 MB.

Proposed by the autocollect scout on 2026-12-25 (transcript `.data/pipeline/logs/scout_8bit/scout.20261225_074533_901625.jsonl`).
