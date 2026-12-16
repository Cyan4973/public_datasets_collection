# Hansen/UMD/Google/USGS/NASA Global Forest Change v1.12 (2000-2024, CC BY 4.0): Per-Pixel Year of Gross Forest Cover Loss (lossyear codes 1-24 = 2001-2024) for Every Loss Pixel of a 10x10-Degree 1-arcsec Tile, Row-Major, UInt8

- Candidate id: `hansen_gfc2024_forest_loss_year_u8`
- Width: uint8
- Quantity: Year of stand-replacing forest-cover loss detected from the Landsat time series, coded 1..24 (2001..2024) on the 1 arc-second grid. Clearing patches give runs of identical years (mean run ~7 pixels along rows in the Arc of Deforestation) with frontier progression across years.
- Source: https://storage.googleapis.com/earthenginepartners-hansen/GFC-2024-v1.12/download.html
- Resources: https://storage.googleapis.com/earthenginepartners-hansen/GFC-2024-v1.12/lossyear.txt, https://storage.googleapis.com/earthenginepartners-hansen/GFC-2024-v1.12/Hansen_GFC-2024-v1.12_lossyear_10S_060W.tif, https://storage.googleapis.com/earthenginepartners-hansen/GFC-2024-v1.12/Hansen_GFC-2024-v1.12_lossyear_00N_060W.tif
- License: CC-BY-4.0
- License evidence: https://storage.googleapis.com/earthenginepartners-hansen/GFC-2024-v1.12/download.html
- License quote: This work is licensed under a Creative Commons Attribution 4.0 International License. You are free to copy and redistribute the material in any medium or format, and to transform and build upon the material for any purpose, even commercially.
- Natural record: One 10x10-degree lossyear tile (40000x40000). Sample = the lossyear code of every nonzero (loss) pixel of the tile in row-major order. Zero means 'no loss', and loss pixels are the event population. A whole tile is 1.6 GB, above the 1 GB cap, so extracting the loss events keeps each tile whole without tiling it.
- Estimated samples: 10
- Estimated primary values: 800,000,000
- Estimated download bytes: 1,000,000,000
- Estimated primary bytes: 800,000,000
- Decode path: Classic little-endian TIFF, 40000x40000, 8-bit, Compression 5 (LZW, MSB-first, early-change), Predictor 1, one row per strip (40000 strips). A pure-Python LZW decoder handled 401 rows (16.04M px) in 0.93 s, so a full tile takes ~90 s. Keep x != 0 in row-major order. Pick ~10 tiles across biomes with moderate loss fractions so each sample stays ~30-120 MB: e.g. 00N_100E, 10N_100E, 30N_090W, 50N_090W, 60N_100E, 00N_010E, 10S_050W, 50N_010E. Pin size + sha256 per tile.
- Novelty kind: new_modality
- Measurement type: forest_loss_year_raster
- Instrument line: umd_glad_landsat_forest_change_lossyear
- Archive collection: earthenginepartners_hansen_gfc
- Novelty evidence: novelty.py --url on the GFC-2024-v1.12 bucket gives only same-host (storage.googleapis.com) matches with unrelated recipes. --terms lossyear deforestation: no recipe, registry or ledger hits. --type forest_loss_year_raster: 0. The vocabulary has no forest-change/disturbance-year material. The closest are burned_area_raster (f32) and geo_product_raster class/percent layers.
- Homogeneity: One quantity (loss year code 1-24) from a single product version and algorithm on one grid. Tiles differ by biome only. treecover2000/gain/first/last layers are excluded.
- Risks: The judge may object to dropping the zero (no-loss) class. It is the only way to keep whole tiles under the cap, and the event-list framing is natural for loss rasters. Download is ~100 MB per tile and output can reach ~190 MB per high-loss tile, so sample count is limited (~8-10). Tile choice matters. Pure-Python LZW decode takes ~1.5 min/tile. Row-major event order loses adjacency between rows. Strict v2 neighbours among low-cardinality code streams are possible but unmeasured.
- Probe evidence: lossyear.txt lists 504 tile URLs. One-byte range GET on 00N_060W returns 206, Content-Length 112,663,170. First 64 KB of the IFD shows 40000x40000, 8-bit, Compression 5, Predictor 1, 40000 row strips. Range-fetched rows 15000-15400 of 10S_060W (961,538 bytes) and decoded them with stdlib LZW (all rows exactly 40000 px). Result: 0 at 88.4%, codes 1-24 each 0.2-1.5%. 1,863,733 nonzero pixels with mean run length 7.3.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_8bit/scout.20261216_063926_628002.jsonl`).
