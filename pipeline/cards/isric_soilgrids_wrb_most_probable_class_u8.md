# ISRIC SoilGrids 2.0 WRB Reference Soil Group Map (CC BY 4.0): Per-Pixel Most Probable World Reference Base Soil Class Index (0-29, 255 nodata) on the 250 m Homolosine Grid, One 4096x4096 GeoTIFF Tile per Sample, UInt8

- Candidate id: `isric_soilgrids_wrb_most_probable_class_u8`
- Width: uint8
- Quantity: Index of the most probable WRB reference soil group predicted per 250 m pixel by the SoilGrids random-forest model (230k profiles plus environmental covariates). Large soil-landscape patches with mixed boundaries; each tile has a few dominant classes and a long tail.
- Source: https://files.isric.org/soilgrids/latest/data/wrb/MostProbable/
- Resources: https://files.isric.org/soilgrids/latest/data/wrb/MostProbable/250.tif, https://files.isric.org/soilgrids/latest/data/wrb/00_README, https://files.isric.org/soilgrids/latest/data/README.md
- License: CC-BY-4.0
- License evidence: https://files.isric.org/soilgrids/latest/data/README.md
- License quote: The SoilGrids maps are publicly available under the [CC-BY 4.0 License](https://creativecommons.org/licenses/by/4.0/).
- Natural record: One published MostProbable GeoTIFF tile (4096x4096), written row-major including the 255 nodata code. Only land tiles with >=50% valid pixels are kept. Ocean-only tiles are 405-byte stubs.
- Estimated samples: 35
- Estimated primary values: 587,000,000
- Estimated download bytes: 25,000,000
- Estimated primary bytes: 587,000,000
- Decode path: Classic little-endian TIFF, 4096x4096, 8-bit, Deflate, Predictor 1, 2048 strips of 2 rows. Use zlib.decompress per strip and concatenate. The directory listing gives ~460 numbered N.tif tiles (0.4-0.75 MB each). Select ~35 land tiles across continents (valid fraction >=50%) and pin sizes + sha256.
- Novelty kind: new_quantity
- Measurement type: soil_class_raster
- Instrument line: isric_soilgrids_random_forest_wrb
- Archive collection: isric_soilgrids_files
- Novelty evidence: novelty.py --url matches the same SoilGrids archive as accepted isric_soilgrids_clay_i16 (clay fraction, i16, different files). --terms wrb: no recipe or registry hit. --type soil_class_raster: 0. No soil taxonomy class material exists at any width.
- Homogeneity: One quantity (most probable WRB class index) from one model run (SG2017_WRB re-run) on one grid. The 30 per-class probability layers are excluded as siblings.
- Risks: Weakest of the four. Low-cardinality categorical raster in the 8-bit geo_product_raster group, which is saturated, though geomorphon, HydroSHEDS DIR and MRMS PrecipFlag class maps were recently accepted. A Strict v2 collision with WorldCover/geomorphon-like class streams is possible. Some tiles are dominated by 2 classes (tile 250: 48.9% + 38.5%). Same archive as an accepted family. The class-index-to-name mapping must be documented from the VRT/QML metadata.
- Probe evidence: The directory listing of wrb/MostProbable shows ~460 N.tif tiles. HEAD: 100.tif is 493,308 bytes, 250.tif 745,209, 300.tif 405 (empty stub). Downloaded 250.tif (0.75 MB) for a stats probe. TIFF: 4096x4096, Deflate, Predictor 1, 2048 strips. Histogram: 6: 48.9%, 11: 38.5%, 18: 6.9%, 15: 2.9%, 25: 0.3%, 255: 2.3%, plus 3, 4, 5, 7, 12, 20, 21, 24, 26, 29 at <0.1% each.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_8bit/scout.20261216_063926_628002.jsonl`).
