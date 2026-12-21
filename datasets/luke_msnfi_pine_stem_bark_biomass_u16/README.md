# Luke MS-NFI 2023: Scots pine stem-and-bark biomass (uint16, 10 kg/ha)

This recipe collects 43 forest-dominated TM35 1:50 000 map sheets from
Luke's (Natural Resources Institute Finland) Multi-Source National Forest
Inventory raster map of 2023 for the theme `bm_manty_runkokuori_`, "Biomass,
pine, stem and bark 2023 (10 kg/ha)". Each sheet is 48 km × 24 km, which is
3000 × 1500 pixels at 16 m on the ETRS-TM35FIN grid. Every sample is one
sheet's native uint16 raster in row-major order (north to south, west to
east): 9,000,000 bytes. In total the recipe writes 43 samples and 387,000,000
bytes.

Attribution required by the licence (CC BY 4.0, README-2023.txt §1):
**©Natural Resources Institute Finland, 2023**, "The Multi-source National
Forest Inventory Raster Maps of 2023". The NLS Topographic Database was used
in making the product.

Run:

1. `bash staging/luke_msnfi_pine_stem_bark_biomass_u16/download.sh` fetches about 534 MB by byte range.
2. `bash staging/luke_msnfi_pine_stem_bark_biomass_u16/build.sh`
3. `bash staging/luke_msnfi_pine_stem_bark_biomass_u16/verify.sh`

## Source and natural record

Luke publishes one national GeoTIFF per theme and inventory year on the
Funet geodata mirror (`www.nic.funet.fi/index/geodata/luke/vmi/2023/`). The
2023 pine stem-and-bark file is 2,992,650,893 bytes. It is 42240 × 73472
uint16 pixels, about 6.2 GB decoded, stored as 512×512 LZW tiles with
Predictor 1, GDAL_NODATA 32767 and GDAL overviews. The whole raster is
far over the 1 GB cap.

README-2023.txt §2 states that "for delivery, each theme is divided into
subsets according to the Finnish TM35 division of maps from the National
Land Survey". The recipe uses that division as its record boundary. One
sample is one TM35 1:50 000 sheet × one inventory year (2023), with the full
official JHS 197 sheet extent. Funet does not host per-sheet files, so each
sheet window is cut from the national mosaic. Sheets are not re-tiled or
sharded.

TM35 sheet geometry works as follows. 1:200 000 sheets are 192 km × 96 km,
with rows K..X (no O) starting at N 6 570 000 and columns 2..6 starting at
E −76 000. Each extra digit picks a quarter: 1 = SW, 2 = NW, 3 = SE, 4 = NE.
So a 1:50 000 sheet such as `Q514` has two digits after the 1:200 000 code.
This formula reproduces all 1,523 sheet placements in the NLS
`mml/dem10m/dem10m_direct.vrt` on Funet with 0 mismatches. Seven of those
corners are hard-coded in `scripts/selftest.py`. Every 1:50 000 sheet edge
falls exactly on the raster's 16 m grid (tiepoint E 57632, N 7778304).

## Sheet selection (metadata only)

`scripts/select_sheets.py` reads only the TIFF header: the IFD,
TileOffsets and TileByteCounts. It never reads pixel values.

1. Candidates are the 624 1:50 000 sheets that lie fully inside the raster.
2. Each sheet's score is the overlap-weighted mean LZW `TileByteCount` of
   its covering tiles. Areas outside forestry land (lakes, sea, fields,
   built-up land, Russia) are long 32767 runs. They compress to about
   1.9 KB per tile, while forest pixels compress to about 0.5 MB per tile.
   So the score tracks the forest share.
3. The rule keeps sheets with a score of at least 480,000. It then keeps
   only the best child of each 1:100 000 parent, with ties broken by sheet
   code. This spreads the selection from southern Finland (row L) to
   Lapland (row W) and avoids lake districts and the coast.

The result is pinned in `scripts/sheets.tsv`: 43 sheets. `download.sh` and
`build.sh` re-run the rule on the pinned header and fail if the result
differs.

## Pipeline

- `download.sh` runs these steps:
  - A HEAD request checks Content-Length, Last-Modified and ETag.
  - It fetches README-2023.txt and checks its pinned SHA-256.
  - It fetches header bytes 0..131071 and checks their pinned SHA-256. That
    hash fixes every tile offset and byte count.
  - `msnfi.py plan` lists 138 contiguous same-row tile runs (1041 tiles,
    533,682,334 bytes).
  - Each run is fetched with `curl --range` into a `.part` file, then
    checked for its exact size and renamed. Complete runs are skipped on
    re-runs.
  - `check-downloads` checks each tile. It must start with an LZW Clear code
    and carry its GDAL 4-byte size leader. The last tile of each run must
    decode to exactly 524,288 bytes.
- `build.sh` runs the synthetic self-test, then LZW decoder A
  (`scripts/msnfi_tiff.py`). It crops each sheet window and writes
  `samples/<id>/msnfi2023_pine_stem_bark_biomass_10kg_per_ha_u16/msnfi2023_<sheet>.bin`,
  the index `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
  Each index row records the sheet, the corner coordinates, the pixel
  window, the SHA-256 and the counts of 32767, 32766 and 0.
- `verify.sh` runs an independent TIFF reader, LZW decoder (prefix-chain
  table, code width derived from the table size) and geometry
  (`scripts/verify_msnfi.py`). It re-decodes every covering tile,
  byte-compares every row of every sample, recounts all values, re-checks
  the value policy and the index fields, and checks the manifest totals.

## Values and missing-value policy

- Valid pixels hold the pine stem-plus-bark dry biomass in units of
  10 kg/ha.
- 0 means forestry land with no pine.
- 32767 means the pixel is outside forest, poorly productive or unproductive
  land, or outside Finland.
- 32766 means no result could be computed (for example, clouds).
- Both sentinels stay in place and are counted.
- Build and verify fail on these conditions:
  - any value in 30001..32765
  - any single value covering 80% or more of a sample
  - fewer than 1000 distinct values
- Verify also fails when fewer than 25% of pixels are valid.

Calibration tiles with similar byte counts had about 1–12% of pixels at 32767 and
2–31% at 0. The largest valid value was about 8k–12k, with 6k–9k distinct
values per tile. Sheet W433 decoded end to end at author time to 8.2% 32767,
7.2% zeros, a largest value of 7718 and 7029 distinct values.

## Scope decisions

- **One theme and one year only.** The 44 other themes are left out:
  spruce, broad-leaved and the other compartments have different scales,
  and volume, height, age and class maps are 8–10-bit or categorical. The
  2015–2021 products of the same sheets are left out too: they share the
  same 32767 land mask and would be near-duplicates. The 2015–2019 Funet
  folders also carry no README, so their licence text is not on the mirror.
- These are model estimates (k-NN imputation from NFI plots and Sentinel-2
  imagery), not field measurements. Pixel-level errors are large (README
  §4.4). This is the official published product.
