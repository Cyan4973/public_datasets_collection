# CTrees California 2020 tree canopy height uint8 development

## Outcome

Accepted `ctrees_ca2020_naip_tree_height_u8`. It holds 7 whole quarter-quad tiles from the CTrees "Sub-Meter Canopy Tree Height of California in 2020" map, v1.

The source map was made by a U-Net applied to 2020 USDA NAIP 0.6 m aerial imagery and trained with airborne lidar (Wagner et al., RSE 2024). Each sample is one complete NAIP quarter-quad tree-height COG, decoded to its native uint8 raster.

This is the corpus's first canopy- or vegetation-height raster at any width, locally or downstream. The modality, uint8 geospatial product rasters, already exists: `esa_worldcover_landcover_tiles_u8`, `jrc_global_surface_water_occurrence_u8`, `mpc_modis_mod15a2h_fpar_u8` and `mpc_usda_cdl_confidence_u8`. The novelty is therefore a new quantity: a continuous quantized physical height.

Measured breadth (zlsim) is OK. The nearest family is downstream `met_painting_rgb_plane_u8`, at feature distance 0.0458 but compression loss 0.19, so the two are not compression-equivalent.

## Source and rights

- Source: the producer's bucket `s3://ctrees-tree-height-ca-2020/v1/` (CTrees, AWS Open Data / ASDI, us-west-2), read over anonymous HTTPS. It is not requester-pays.
- Population: 11,076 COGs, 345,155,715,605 bytes (listing taken 2026-11-29; all objects LastModified 2024-04-16).
- Pinned objects: 7 files, 585,570,569 bytes. Each has its S3 ETag (`md5(md5(file))-1`), size and IFD0 dimensions in `sources.tsv`, and a SHA-256 recorded in `download_plan.tsv`.
- License: CC BY 4.0. The AWS Open Data registry entry `ctrees-california-vhr-tree-height.yaml` gives `License: https://creativecommons.org/licenses/by/4.0/` for Resource ARN `arn:aws:s3:::ctrees-tree-height-ca-2020/`.
- Required citation (kept in manifest and README): Wagner, Roberts, Ritz, Carter, Dalagnol, Favrichon, Hirye, Brandt, Ciais, Saatchi, *Sub-meter tree height mapping of California using aerial images and LiDAR-informed U-Net model*, Remote Sensing of Environment 2024, doi:10.1016/j.rse.2024.114099.
- Bucket `README.txt`: "There is a scale factor of 2.5: the height in meters is the value of the pixel divided by 2.5."

## Shape and conversion

Each natural record is one NAIP quarter-quad COG, `v1/<naip_name>_tree_height.tif`. The file is a little-endian BigTIFF with these properties:

- IFD0 is uint8, 1 band, LZW, predictor 2, 512×512 tiles;
- `GDAL_NODATA` is 255 and `SCALE_FACTOR` is 2.5;
- the file also carries 5 overview IFDs.

The recipe decodes IFD0 only, in four steps:

1. It checks the GDAL block leader and trailer of each tile.
2. It TIFF-LZW-decodes each tile (MSB-first, early change) to exactly 262,144 bytes.
3. It undoes predictor 2 per 512-byte row, mod 256.
4. It crops edge-tile padding to ImageWidth × ImageLength.

Output is a row-major raw uint8 raster, rows north to south, in the tile's NAD83 / UTM 10N or 11N grid.

Codes are emitted unchanged:

- Height in metres is code / 2.5, on a 0.4 m lattice. The scale is documented, not applied.
- Code 0 (no tree) is kept.
- Code 255 (`GDAL_NODATA`) is kept in place.

Correction to the recipe's description: the 255 region is not an irregular footprint collar. In every tile it is exactly the first 64 columns of every row plus the last 64 rows, a fixed strip along the west and south edges. There are no interior 255s, and the count is exactly 64·(W+H−64) per tile. This is most likely the producer model's inference margin. It is native source content and does not affect the conversion.

The scope is 7 forest-dominated tiles, one per California forest region:

- m_3611817_ne: southern Sierra / Kings Canyon
- m_3711936_nw: Sierra NF
- m_3712255_ne: Santa Cruz Mountains redwood
- m_3812046_se: Stanislaus
- m_3912017_sw: Plumas
- m_4112337_ne: Klamath
- m_4112416_sw: Smith River redwood

The count is limited by the 1 GB cap. Every quarter-quad is about 10k × 12k px, so an eighth whole tile would exceed 1e9 bytes, and collect-not-prepare forbids cropping.

## Accepted output

- Primary series: `tree_height_x2p5_u8` (uint8, native_numeric, role primary).
- Samples: 7.
- Primary values = bytes: 850,051,200.
- Minimum sample: 114,379,200 values (m_4112337_ne, 9360×12220).
- Median sample: 122,010,000 values (m_3712255_ne, 9960×12250).
- Maximum sample: 126,164,500 values (m_3711936_nw, 10150×12430).
- Source bytes: 585,570,569 (LZW ratio 0.689 of raw).
- Nodata (255): 9,907,328 values in total, 1.166%; 1.14–1.20% per tile.
- Zero code: 0.57–4.63% per tile.
- Maximum valid code: 161–212 (64–85 m). Mean valid height: 12.6–29.6 m.
- Distinct codes per tile: 163–214, contiguous from 0 to the maximum, plus 255.
- Dominant code: at most 8.3% of a tile (code 1, 0.4 m, Kings Canyon).

## Judge checks

- `python3 tools/autocollect/gate.py staging/ctrees_ca2020_naip_tree_height_u8`: PASS, no warnings.
- `bash staging/ctrees_ca2020_naip_tree_height_u8/verify.sh`: PASS in 37 s. The run covered:
  - the self-test;
  - re-decoding all 7 tiles to byte equality;
  - 24 tiles per image (the corners included) checked against the independent bit-serial LZW decoder and the plain-loop predictor;
  - SHA-256, index and manifest totals.
- `build.sh` reads only local `.data` files.
- Code read: `ctrees_cog.py` decoders, layout checks and the self-test, which uses an independent encoder and synthetic COGs with edge tiles and an overview.
- Byte inspection with stdlib scripts in `/tmp/autocollect/ctrees_ca2020_naip_tree_height_u8/`:
  - Histograms are contiguous and smooth: adjacent-code ratio at most 1.22, parity balanced, code mod 5 near-uniform.
  - Quantiles differ plausibly by region; the redwood median is about 28 m.
  - Mean |Δ| across 512-px tile seams equals the mid-tile value, so tile placement is correct.
  - Neighbour-equality does not depend on pixel phase, so the grid is not upsampled.
  - Coarse ASCII maps show coherent canopy structure.
  - The nodata geometry was measured row by row (see the correction above).
- Rights: the judge fetched the registry YAML and bucket README.txt and confirmed CC BY 4.0 on the exact ARN. HEAD on a pinned object matches its ETag and size. A grep of the recipe finds no credentials.
- Novelty: `novelty.py --url` (bucket and registry page), `--terms` (ctrees, tree height, canopy height, NAIP, canopy, GEDI, forest or vegetation height, CHM, nDSM), `--type/--instrument/--archive` (0/0/0) and `--vocabulary`. None shows a canopy-height raster in the local corpus, the registry, the ledger or downstream.
- Volume: the 7-sample count is justified by the 1 GB cap and whole-record collection. Precedents: `gwosc_o3b_h1_bulk_strain_f64` (7 whole records) and `umbra_spotlight_sicd_complex_slc_f32` (10).
