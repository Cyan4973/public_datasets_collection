# gNATSGO root-zone available water storage int16 development

## Outcome

Accepted `mpc_gnatsgo_rootznaws_root_zone_water_storage_mm_i16`. It holds the USDA-NRCS gNATSGO (July 2020) root-zone available water storage values (`rootznaws`, RZAWS) as native signed 16-bit integer millimetres over deep-soil CONUS tiles. The source is the Microsoft Planetary Computer `gnatsgo-rasters` collection.

This family is distinct from the accepted `mpc_gnatsgo_nccpi3all_crop_productivity_f32`. That recipe uses the same collection and the same IFD-3 convention, but a different asset file (a dimensionless NCCPI crop-productivity index on a 0.001 lattice, float32) and a different width. Only 7 of the 50 tiles here appear in its 48-tile set. Here the payload is a physical quantity in mm: the plant-available water the soil holds within the root zone (down to 150 cm or a root-restricting layer). NRCS computes it per map unit and rasterizes it at 10 m.

## Source and rights

- Source: Planetary Computer STAC `gnatsgo-rasters`, with blobs under `soils.blob.core.windows.net/gnatsgo/july2020/tiles/`. Access is by anonymous short-lived SAS from `/api/sas/v1/token/soils/gnatsgo`; it is never stored or logged.
- License: CC0-1.0, declared in the collection record. The record lists USDA-NRCS as licensor, producer, processor and host; the data are a US federal product. `download.sh` saves `collection.json` and checks the id, license, NRCS licensor and the documented `rootznaws` asset; `verify.sh` repeats the check offline.
- Pinning: 50 conus items are pinned in `sources.tsv`, each with its href, file size, the sha256 of the first 16,384 header bytes, the 16 IFD-3 tile offsets and byte counts, and one IFD-0 check-tile pointer. `download.sh` also requires that the live listing still has 357 conus items and that every pinned href, `file:size` and shape is unchanged.

## Shape and conversion

- Natural record: one gNATSGO CONUS tile, a 163.84 km square of 16384x16384 pixels at 10 m.
- Sample: the tile COG's own published reduced-resolution overview IFD 3 (2048x2048 at 80 m, NewSubfileType 1).
- Downloaded per tile: the 16 KB header, the contiguous IFD-3 span and one native IFD-0 tile.
- Decoding: inflate the 16 Deflate tiles (Predictor 1, SampleFormat 2, BitsPerSample 16) and stitch them north row first, west column first. Values are written unchanged; `-9999` nodata stays in place.
- Native-value proof: IFD3[i][j] == IFD0[8i][8j] holds on all 4,096 positions of the check window for every tile, with at least 3,481 valid matches per tile. `download.sh`, `build.sh` and `verify.sh` all apply the check, and verify uses its own TIFF reader. The overview is therefore a nearest-neighbour decimation, not an average.
- Selection, for width honesty:
  - All 348 full-size CONUS tiles were probed on IFD 5. 258 have nodata at most 0.40.
  - A tile is eligible only if at least 0.30 of its valid IFD-5 values exceed 255 mm. The CONUS median is 0.078.
  - Exactly 50 tiles qualify and all are kept. They cover the Corn Belt, the Plains, the Palouse, the Mississippi valley and the northern-Minnesota peatlands.
  - Build and verify require a share of at least 0.25 on the actual sample.

## Accepted output

- Primary series: `rootznaws_mm_i16`, int16 little-endian, signed.
- Samples: 50, each 2048x2048 = 4,194,304 values (8,388,608 bytes).
- Primary values: 209,715,200
- Primary bytes: 419,430,400
- Range-fetched tile bytes: 71,039,107 (headers 819,200; IFD-3 spans 69,142,114; IFD-0 check tiles 1,077,793). That is about 4.5% of the 1,562,222,779 bytes of the full COGs.
- Valid values: 0..900 mm; per-tile maximum 300–900. Pooled, there are 553 distinct valid values; per tile 145–356.
- Fill (-9999): pooled 0.0567, per tile 0.0016–0.3252.
- Share of valid values above 255 mm: pooled 0.532, per tile 0.306–0.892.
- Top single value per tile: 3.3–28.7% of pixels.
- Mean row run: 1.92–6.28 px (mean 3.43).
- Vertical-neighbour equality: 0.49–0.87.
- Strict v2: STRONG.
  - best_bf 8.36, top op `zl.range_pack`, Transformer gap -17.15%.
  - Nearest family: `usgs_3dep_cameronpeak_vq1560ii_scan_angle_i16` (fdist 0.355, d_bf 0.226, c_top3 0.484), not a clone.
  - No redundant, sibling, fill or interleave warnings.

## Judge checks

- `gate.py`: PASS with no warnings. I re-ran `verify.sh` myself: exit 0 in 15 s, 50/50 `ok`, native check 4096/4096 on every tile, and the independent decode matches the build byte for byte.
- Bytes: I decoded 7 spread samples with `struct '<h'`.
  - The only negative value is -9999. Valid values are integer mm with medians of 209–303.
  - The 775–900 mm values come from the northern-Minnesota tile (histosols), which is physically plausible.
  - The high byte takes values 0–3, so the int16 width is used honestly.
  - A raster window shows the polygon mosaic, and horizontal and vertical equality are 0.71 and 0.76, so stitching and orientation are correct.
  - The index statistics match my recomputation.
- Tiles: 50 unique items; the bounding boxes are disjoint 163,840 m squares; all sample sha256 hashes are distinct.
- Selection claims: recomputed from `probe_ifd5.tsv`. 348 probed, 258 with nodata at most 0.40, 50 eligible with the flag consistent, and `sources.tsv` is exactly that set.
- Rights: I read `collection.json` (CC0-1.0, NRCS licensor). There are no credentials in any script, TSV or README, and no `sig=` in any log. `build.sh` uses local files only.
- Novelty:
  - `novelty.py --url` crashes on the blob host ('Invalid IPv6 URL'). With `--terms`, the only match is the 32-bit nccpi sibling.
  - The type, instrument and archive query found only the same-archive nccpi recipe.
  - The vocabulary has no 16-bit soil-survey map-unit raster.
  - There are no downstream matches.
  - The label is `new_quantity`.
- Leftover: `scripts/__pycache__` comes back on every build because `python3 -I` ignores `PYTHONDONTWRITEBYTECODE`. It is gitignored and harmless, the same as in the nccpi sibling.
