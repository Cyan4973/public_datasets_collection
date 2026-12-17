# ArcticDEM v4.1 32 m mosaic elevation float32 development

## Outcome

Accepted `pgc_arcticdem_v41_mosaic_dem_elevation_f32`. It holds the native IEEE float32 surface-elevation layer (`*_dem.tif`) of the Polar Geospatial Center ArcticDEM v4.1 32 m mosaic, one whole 100 km tile per sample.

This family is distinct from the accepted `pgc_arcticdem_v41_mosaic_dem_count_u8`. That recipe reads the `*_count.tif` file of the same tile directories, the uint8 count of contributing strip DEMs. This recipe reads `*_dem.tif`, a different file holding the elevation itself, which has not been ingested at any width. The 21 tile ids here are a subset of the count recipe's 60 tile ids, because both strides run over the same sorted key list.

## Source and rights

- Source: `s3://pgc-opendata-dems/arcticdem/mosaics/v4.1/32m/`, read over anonymous HTTPS (us-west-2, not requester-pays). The listing has 2,485 `*_32m_v4.1_dem.tif` keys, LastModified 2023-07-08.
- Pinned objects: 21 COGs, 580,066,527 bytes. Each has a pinned size and an S3 multipart ETag (8 MiB parts) that is recomputed after download. SHA-256 is recorded in `download_plan.tsv` and re-checked by build and verify.
- License: CC BY 4.0.
  - The AWS Open Data registry entry `pgc-arcticdem.yaml` applies it to `arn:aws:s3:::pgc-opendata-dems/arcticdem/mosaics/`.
  - The PGC STAC collection `32m.json` and every per-tile STAC item state `"license": "CC-BY-4.0"`.
  - Each item's `dem` asset is declared float32, unit meter, nodata -9999.
- Citation: Porter et al. 2023, ArcticDEM Mosaics v4.1, doi:10.7910/DVN/3VDC4W, with the NSF-OPP acknowledgement. Both are recorded in the manifest.

## Shape and conversion

- Natural record: IFD 0 of one `<tile>_32m_v4.1_dem.tif`, 3131 × 3131 = 9,803,161 float32 values in row-major order (EPSG:3413, 32 m pixels).
- Selection:
  - Sort the 2,485 keys by byte order and take every index i with i % 64 == 32, which gives 39 candidates.
  - Keep the candidates whose pinned PGC `density.txt` is at least 0.95, which gives 21 tiles.
  - No tile is chosen by hand.
- Regions: 2 Greenland ice sheet, 1 Baffin Island, 2 Northwest Territories, 1 western Alaska, 4 north-east European Russia / Urals, 11 Siberia / Russian Far East.
- Decode:
  - The BigTIFF reader is pure stdlib, inherited from the count_u8 recipe.
  - Each 512 × 512 tile is LZW-decoded (MSB-first, early change).
  - Predictor 3 is undone per 2,048-byte row: a running byte sum, then the 4 big-endian byte planes are de-interleaved.
  - Edge padding (GDAL 0.0) is cropped.
  - Values are written bit-exact as little-endian float32, with no rescaling or re-quantization.
- Nodata: -9999 is kept in place, so the full 2D raster is intact. NaN or inf is fatal.
- Every valid value is checked to lie on the 1/128 m lattice. Build checks this in the float domain and verify checks it again in the integer bit domain.
- The density check is one-sided: the valid fraction must be at least density − 0.03. `density.txt` counts strip-DEM coverage, and the 32 m layer can be more complete; for example 38_16 has density 0.957 and no nodata pixels.

## Accepted output

- Primary samples: 21. Every sample is 9,803,161 values (39,212,644 bytes).
- Primary values: 205,866,381
- Primary bytes: 823,465,524
- Valid elevation range: −9.88 m to 3,535.69 m (WGS84 ellipsoidal). Per-tile ranges run from 2,282–2,644 m (north Greenland) to 78–3,536 m (Kamchatka).
- Distinct values per tile: 11,370 to 264,153.
- Nodata: 315,701 pixels in total.
  - 0 in 11 tiles.
  - 3 to 50,048 in 9 tiles.
  - 246,222 (2.51%) in 46_69.
  - Note: the README says "0 in 12 … eight more". The index shows 11 and 9. This is a documentation miscount only; the output is unaffected.
- SHA-256 of the concatenated per-sample SHA-256 hex digests, in index order: `65842d250fcfb96d8c46530362e53ae683fb23513927c3f6dc39167061a7e471`
- Strict v2: STRONG. The nearest family is `nd:cms_PV_y` at fdist 0.6319; best_bf 3.25 (`zl.tokenize_numeric_sorted`); transformer gap −8.85%. No redundant series and no sibling, fill or interleave warnings.

## Judge checks

- `python3 tools/autocollect/gate.py staging/pgc_arcticdem_v41_mosaic_dem_elevation_f32`: PASS, no warnings.
- `bash staging/.../verify.sh` (run by the judge): exit 0.
  - All 21 tiles were re-decoded byte-equal, with 8 reference-decoder cross-check tiles per image.
  - The lattice, NaN and nodata checks passed in the bit domain, and SHA-256, ETags, index statistics and manifest totals matched.
- Independent decode: I wrote my own LZW + predictor-3 decoder in `/tmp` from the TIFF spec. It reproduced the samples byte for byte on tiles 24, 48 and 6 of 46_69, tiles 0 and 30 of 27_42, and tiles 17 and 42 of 76_24. These include cropped corner and edge tiles, and the cropped padding was 0.0.
- Byte statistics on 27_42, 57_69, 76_24 and 46_69 (stdlib `array`/`struct`):
  - No 0.0 values.
  - All 128 lattice positions evenly used (bins within ~10%).
  - Equal-neighbour rate 0.7–1.6% and longest constant run 7–34 px.
  - Mean |dx| 0.06 m on the ice sheet to 4.2 m in Kamchatka.
  - Mantissa trailing-zero counts fall off geometrically from the floor set by each value's magnitude.
  - About 77k integral-metre values per tile, matching 1/128 of each tile.
- Width: float32 is PGC's native storage type, and values need up to ~452k lattice steps, more than 16 bits.
- Rights: I fetched the AWS registry YAML, the STAC collection `32m.json` and STAC item `76_24_32m_v4.1.json` myself. All three state CC BY 4.0, and it covers the exact bucket path. No credentials appear in any script.
- Novelty: `novelty.py` crashes on a malformed URL in some existing recipe, so I ran it through a `/tmp` wrapper that skips bad URLs.
  - The URL and term matches hit only the accepted count_u8 sibling, which uses a different file and quantity.
  - The `--type/--instrument/--archive` check found no same instrument line or archive. The 32-bit DEMs are mapzen terrarium (int32 fixed point) and BlueTopo (f32 bathymetry).
  - The downstream 32-bit corpus has only point-table elevations.
