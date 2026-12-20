# swisstopo Swiss Map Raster 25: National Map 1:25,000 palette indices (uint8)

Source: ©swisstopo, National Map 1:25,000 (Swiss Map Raster 25), data.geo.admin.ch.

## What is collected

The National Map 1:25,000 is swisstopo's official topographic map. Its digital
form, the Swiss Map Raster 25, is published as one cloud-optimized GeoTIFF per
map sheet and variant in the STAC collection
`ch.swisstopo.pixelkarte-farbe-pk25.noscale`. The **komb** (colour combination)
variant is an 8-bit palette image (Photometric = Palette, LZW, 512x512 tiles)
of 14000 x 9600 pixels at 1.25 m. Each pixel stores an index into swisstopo's
cartographic colour table: 1 = white background, 3 = forest green, 11 = brown
contours, 22 = lake blue, several separate near-black indices for lettering,
linework and rock drawing, and so on. About 25-32 indices occur per sheet.

This recipe emits those stored indices unchanged: one sample per complete
sheet, which is the full-resolution IFD0 raster cropped to 14000 x 9600, in
row-major order from the north-west corner. The colour map is **not** applied.

- Series `palette_index_u8`: 6 samples x 134,400,000 bytes = 806,400,000 bytes.
- Download: 6 GeoTIFFs, 101,201,854 bytes.

| sheet | edition | komb bytes | probe mode share (index 1) |
|------:|--------:|-----------:|---------------------------:|
| 1089 | 2024 | 16,170,614 | 0.452 |
| 1135 | 2022 | 17,312,461 | 0.571 |
| 1185 | 2023 | 13,490,865 | 0.668 |
| 1216 | 2022 | 17,578,517 | 0.561 |
| 1251 | 2023 | 18,798,004 | 0.731 |
| 1290 | 2023 | 17,851,393 | 0.622 |

The probe mode share was measured on every third tile row. The build logs the
exact share for each full sheet.

## Homogeneity

The recipe uses one product, scale and production line, with one colour table
throughout. Every sheet is a latest-edition komb raster at 1.25 m, and the
download and the verify steps both check that all 6 sheets carry the same
768-entry ColorMap (SHA-256 pinned in `sources.tsv`). The following are
deliberately excluded:

- `kgrs`: the same pixels with a different index numbering
- `krel`: the RGB relief variant
- 2.5 m assets, older editions, and the 1:50k/100k/200k map collections

## Selection

`scripts/discover.py` re-derives the selection. It was probed on 2026-12-20:

1. Page all 703 STAC items (260 sheets).
2. Keep the regular sheets 1000-1999, take the latest edition per sheet by the
   year in the item id, and require a 1.25 m komb asset. 253 sheets remain.
3. Keep interior sheets only, meaning all 8 grid neighbours exist (found from
   the bbox centres). This drops the border and perimeter sheets with
   out-of-perimeter areas. 166 sheets remain.
4. In sheet-number order (north to south), take positions
   `floor(step*j + step/2)` for j = 0..5, with step = 166/6.
5. Fill guard: the sampled mode share must be at most 0.75, otherwise the next
   interior sheet is taken. No replacement was needed.

Six sheets is the cap. Seven or more would approach the 1 GB primary limit,
and sheets are never tiled or split.

## Decoding

`scripts/smr_tiff.py` is pure stdlib Python:

- It accepts classic little-endian TIFF only. Magic 43 (BigTIFF) and
  big-endian files fail loudly.
- It reads IFD0 only. The five overview IFDs of the COG are never decoded.
- It checks the IFD0 profile: NewSubfileType 0, BitsPerSample 8,
  SamplesPerPixel 1, Compression 5, Photometric 3, Predictor 1,
  PlanarConfiguration 1, SampleFormat 1, a 768-entry ColorMap, 512x512 tiles,
  and no sparse tiles.
- It implements TIFF 6.0 LZW: MSB-first, 9-12-bit codes, early change,
  Clear 256 and EOI 257, with a byte-string table. Every tile must decode to
  exactly 262,144 bytes. Old-style LSB-first LZW is rejected.
- It assembles the tiles row-major and crops the padding: the right 336
  columns of the last tile column and the bottom 128 rows of the last tile row.

The self-test (run by download.sh and build.sh) covers:

- LZW round-trips against a reference libtiff-convention encoder: 9- to
  12-bit codes, Clear, the KwKwK case, random and map-like data
- a synthetic tiled palette TIFF with right/bottom padding and an overview IFD
- rejection of BigTIFF and of non-palette files

`scripts/verify_smr.py` is an independent implementation. It does not import
`smr_tiff.py`: it has its own IFD reader, and its LZW decoder uses an
accumulator bit reader and a dict string table. It re-decodes every sheet and
requires the result to match the emitted sample byte for byte. During
authoring, both decoders agreed byte for byte on a real tile row of sheet 1089.

## Scripts

- `download.sh`: resumable curl fetch of the 6 pinned assets. It checks each
  file's size and the SHA-256 from the STAC `checksum:multihash`, then the
  TIFF profile and the shared colour table, and decodes one centre tile.
- `build.sh`: decodes the local files only. It writes
  `samples/<id>/palette_index_u8/<item_id>.bin`,
  `index/<id>/samples.jsonl` (with per-sheet min/max/distinct/mode share/sha256)
  and `filtered/<id>/build_stats.json` (full per-sheet histograms).
- `verify.sh`: runs the independent re-decode and byte comparison, and checks
  the index fields, the manifest counts, the colour table and degeneracy
  (fewer than 8 distinct indices, or one index at 95% or more, fails). Mode
  shares of 0.80 or more are logged as fill warnings.

## Licence

swisstopo OGD terms: "The free geodata and geoservices of swisstopo may be
used, distributed and made accessible. Furthermore, they may be enriched and
processed and also used commercially. A reference to the source is
mandatory." (https://www.swisstopo.admin.ch/en/terms-of-use-free-geodata-and-geoservices).
The geocat.ch record for the LK25 (2987a492-a097-46f3-b162-abc1b3115f85) says
"Opendata BY: Open use. Must provide the source." Credit: **©swisstopo**.

## Caveats

- Palette indices are categorical cartographic codes, not magnitudes. The
  precedents are the accepted palette-index (Freedoom textures) and
  class-label raster (CellMap) families.
- Background (index 1) dominates: about 45-73% of pixels on the selected
  sheets.
