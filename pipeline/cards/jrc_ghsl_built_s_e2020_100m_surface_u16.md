# JRC GHSL GHS-BUILT-S R2023A Epoch-2020 Built-Up Surface Grid, 100 m World Mollweide (ESRI:54009) Producer Tiles (10000x10000): Native UInt16 m² of Built-Up Surface per Cell

- Candidate id: `jrc_ghsl_built_s_e2020_100m_surface_u16`
- Width: uint16
- Quantity: Built-up surface area per 100 m x 100 m cell (m², 0-10000), from Sentinel-2/Landsat-based GHSL classification; NoData 65535 (outside domain) kept in place
- Source: https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GHSL/GHS_BUILT_S_GLOBE_R2023A/GHS_BUILT_S_E2020_GLOBE_R2023A_54009_100/V1-0/
- Resources: https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GHSL/GHS_BUILT_S_GLOBE_R2023A/GHS_BUILT_S_E2020_GLOBE_R2023A_54009_100/V1-0/tiles/, https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GHSL/GHS_BUILT_S_GLOBE_R2023A/GHS_BUILT_S_E2020_GLOBE_R2023A_54009_100/V1-0/tiles/GHS_BUILT_S_E2020_GLOBE_R2023A_54009_100_V1_0_R5_C11.zip, https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GHSL/GHS_BUILT_S_GLOBE_R2023A/GHS_BUILT_S_E2020_GLOBE_R2023A_54009_100/V1-0/tiles/GHS_BUILT_S_E2020_GLOBE_R2023A_54009_100_V1_0_R4_C19.zip, https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GHSL/GHS_BUILT_S_GLOBE_R2023A/GHS_BUILT_S_E2020_GLOBE_R2023A_54009_100/V1-0/copyright.txt
- License: CC BY 4.0
- License evidence: https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GHSL/GHS_BUILT_S_GLOBE_R2023A/GHS_BUILT_S_E2020_GLOBE_R2023A_54009_100/V1-0/copyright.txt
- License quote: Any copyright and/or sui generis right on the dataset is licensed under the Creative Commons Attribution 4.0 International (CC BY 4.0) licence [2]. Reuse is allowed provided appropriate credit is given and any changes are indicated.
- Natural record: One producer tile = one zip holding one 10000x10000 UInt16 BigTIFF (LZW, 256x256 tiles, predictor 1, nodata 65535); one sample = the full decoded tile in row-major order
- Estimated samples: 4
- Estimated primary values: 400,000,000
- Estimated download bytes: 150,000,000
- Estimated primary bytes: 800,000,000
- Decode path: curl the tile zip -> zipfile (stdlib) -> BigTIFF IFD parse (struct, tags 324/325 TileOffsets/ByteCounts as LONG8) -> pure-Python TIFF LZW (MSB-first, 9-12 bit codes, clear 256/EOI 257) per 256x256 tile -> assemble 10000x10000 rows (crop edge tiles) -> write LE uint16. Validated in the probe: decoded 60 random tiles of R7_C9 cleanly.
- Novelty kind: new_quantity
- Measurement type: built_up_surface_raster
- Instrument line: jrc_ghsl_built_s_r2023a
- Archive collection: jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GHSL
- Novelty evidence: novelty.py --url matches only jrc_ghsl_pop_e2020_1km_population_grid_f64 (a different GHSL product: GHS_POP, float64 persons per 1 km cell, a different source file). No local or downstream family carries built-up surface area; --type built_up_surface_raster has 0 members and --archive jrc_ghsl has 0. 16-bit geo rasters in the corpus are SoilGrids clay, MODIS NDVI, SRTM/MOLA DEM, OISST, SNODAS, DHW, ITS_LIVE.
- Homogeneity: One product (GHS-BUILT-S total, epoch 2020, R2023A V1-0), one grid (100 m Mollweide), one unit (m² per cell, integer 0-10000), one generation process. Use only total BUILT_S, not the NRES sibling. Pick the densest land tiles (largest zips: R5_C11 40M, R4_C19 37M, R5_C29 37M, R6_C29 36M, i.e. Europe, East and South Asia), one series.
- Risks: Few, large samples: tiles are 200 MB decoded, so the 1e9 cap allows at most 4 (5 would be exactly 1.0e9). The sample count sits below the soft ~5 minimum, but this is collect-not-prepare: no tiling. Zero and fill dominance: the sparse Americas tile R7_C9 was 79.8% zero and 15.1% nodata. Dense tiles should be far lower, but this is unmeasured because the dense zips exceed the probe budget. If the fill share is too high, the builder should rank by the decoded zero share. The pure-Python LZW decode of 4x10^8 values is slow (minutes per tile) but bounded.
- Probe evidence: Directory listing live: 375 tile zips (1.4M-40M). The range GET with -L on R5_C11 returned 206, 1 byte. Downloaded R7_C9 (14.9 MB, metadata probe). BigTIFF tags: 10000x10000, BitsPerSample 16, Compression 5 (LZW), SampleFormat 1, tile 256x256, GDAL_NODATA '65535'. 60 decoded tiles: 6679 distinct values, max 10000, zero 79.8%, 65535 15.1%, nonzero-valid 5.2%, zlib ratio 16.9 (sparse tile). The copyright.txt CC BY 4.0 text was retrieved.

Proposed by the autocollect scout on 2026-12-15 (transcript `.data/pipeline/logs/scout_16bit/scout.20261215_230450_050100.jsonl`).
