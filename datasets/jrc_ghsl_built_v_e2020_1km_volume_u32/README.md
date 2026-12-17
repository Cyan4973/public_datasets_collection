# JRC GHSL GHS-BUILT-V R2023A, epoch 2020, 1 km built-up volume grid (uint32)

Native unsigned 32-bit total built-up volume (cubic metres per 1 km x 1 km
cell, World Mollweide ESRI:54009, epoch 2020) from the JRC Global Human
Settlement Layer GHS-BUILT-V R2023A V1-0 producer tiles. One sample is one
producer tile: a row-major little-endian uint32 grid at the tile's native
shape (1000 x 1000 = 4,000,000 bytes for full tiles).

> Status: built 2026-12-16. 29 of 375 tiles kept (23 full 1000x1000, 6 cropped
> edge tiles), 26,090,000 uint32 values, 104,360,000 bytes. Per-tile SHA-256 of
> the fetched ranges are pinned in `sources.tsv` (`range_sha256`).

## Source and license

- Product directory:
  `https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GHSL/GHS_BUILT_V_GLOBE_R2023A/GHS_BUILT_V_E2020_GLOBE_R2023A_54009_1000/V1-0/`
  (375 tile zips under `tiles/`, all last-modified Tue, 24 Sep 2024; the 156 MB
  global zip is not used)
- `copyright.txt` in that directory (fetched 2026-12-16): "(c) European Union,
  1995-2026 ... Any copyright and/or sui generis right on the dataset is
  licensed under the Creative Commons Attribution 4.0 International (CC BY 4.0)
  licence. Reuse is allowed provided appropriate credit is given and any
  changes are indicated." `download.sh` re-fetches it and fails if the CC BY 4.0
  sentence is gone.
- Citation (JRC data catalogue): Pesaresi M., Politis P. (2023): GHS-BUILT-V
  R2023A - GHS built-up volume grids derived from joint assessment of
  Sentinel2, Landsat, and global DEM data, multitemporal (1975-2030). European
  Commission, JRC. doi:10.2905/AB2F107A-03CD-47A3-85E5-139D8EC63283

## Scope (one product only)

GHS-BUILT-V R2023A V1-0, **total** volume, epoch E2020, 1000 m, ESRI:54009.
Excluded on purpose so that the family stays one regime: the non-residential
split (BUILT_V_NRES), the built-up surface layer (BUILT_S, roughly a constant
multiple of BUILT_V cell for cell), other epochs (near-duplicates of the same
cells), other resolutions, and the EPSG:4326 variants.

Tile shapes: the producer lattice is 1000 x 1000 cells per tile, but JRC
crops tiles touching the land-domain edge to their data extent. Probing 115
small tiles showed shapes from 100x100 up to 1000x1000 (multiples of 100).
The tile is the natural record and is emitted at its native shape. The shape
is recorded per sample (`shape` = [height, width]). Most cropped coastal
tiles are mostly sea and fail the fill rule. Six cropped tiles pass it
(R6_C10 1000x700, R7_C25 600x500, R8_C26 900x1000, R9_C18 1000x500,
R9_C27 300x300, R13_C14 600x1000).

NoData (0xFFFFFFFF) occurs only as whole 100x100-cell sub-blocks outside
JRC's processing domain. For example, R5_C12 has 41 such blocks (41% of
its cells) and no partly filled ones. It is kept in place and counts toward the
fill rule. Over the kept set it is 7.1% of cells; exact 0 is 43.6%.

Selection:

1. **Candidate set**: all 375 tiles, pinned in `sources.tsv`. There is no
   zip-size preselection.
2. **Fill rule (applied at build, re-checked by verify)**: keep a tile only if
   exact-0 cells plus 0xFFFFFFFF NoData cells are at most 65% of its cells.
   This is the same rule as the accepted GHS-POP 1 km recipe. Fill is computed
   from the decoded values, never from zip or TIF sizes. Probes: R5_C11 fill
   0.169 and R12_C14 0.470 (kept); R3_C21 0.767 and R9_C20 0.851 (excluded).
   Build fails if fewer than 15 tiles remain. The fill fractions of every
   tile and the 15 lowest excluded ones are in
   `filtered/<id>/ingest_stats.json`.

## Download

`download.sh` does not fetch whole zips. Each zip has exactly two members:
the tile GeoTIFF at offset 0 and `GHSL_Data_Package_2023_light.pdf`. An HTTP
range `0..range_bytes-1` (range_bytes = local-header offset of the PDF, read
from the zip central directory) returns exactly the GeoTIFF local header and
deflate stream. That is 98,434,895 bytes for all 375 tiles instead of
632,840,007 bytes of zips. A partial member resumes by requesting the
remaining range and appending, with a stall-based abort (`--speed-limit 1024
--speed-time 120`) and no wall-clock limit.

Validation per tile:

- exact length
- local-header name, sizes and CRC32 equal to the pinned central-directory
  values
- complete inflate with matching CRC32
- TIFF assertions: little-endian TIFF/BigTIFF, 1..1000 x 1..1000,
  BitsPerSample=32, SampleFormat=1, Compression=5 LZW, Predictor=1, tiled,
  GDAL_NODATA="4294967295", 1000 m pixel scale, Mollweide citation

The SHA-256 of each fetched range goes to
`downloads/<id>/download_ledger.tsv`. Once these are copied into
`sources.tsv` (`range_sha256`), they are enforced on re-runs.

`discover.sh` documents how `sources.tsv` was produced: listing, then HEAD,
then a 4 KiB tail range per zip. It is not part of the pipeline.

## Conversion

`scripts/ghsl_built_v.py` (pure standard library):

- inflate the member, parse the IFD (classic 42 or BigTIFF 43), read
  TileOffsets/TileByteCounts (LONG or LONG8)
- TIFF LZW decode each 256x256x4-byte block (MSB-first, 9-12-bit codes,
  Clear 256, EOI 257, early change); each block must decode to exactly 262,144
  bytes
- copy the in-image part of each block into the WxH frame (for 1000-cell
  tiles the right and bottom edge blocks are cropped to 232 columns/rows)
- values are copied bit-exactly; there is no rescaling, no narrowing and no
  NoData substitution

Missing values: 0xFFFFFFFF NoData and 0 cells are preserved in place.
**min/max decision:** the index `min`/`max` are computed on the stored uint32
values *including* the NoData sentinel, so `max` = 4294967295 on tiles with
NoData cells. `valid_min`/`valid_max` exclude only NoData, and `nodata_count`
and `zero_count` are recorded.

`build.sh` first runs a synthetic self-test:

- LZW round trips, including table resets
- classic and BigTIFF 300x270 and 100x600 uint32 rasters with padded edge
  blocks
- a 1000x1000 BigTIFF with 4x4 blocks that must decode to exactly 4,000,000
  bytes with both decoders

All 115 probed real members decoded identically with both decoders.
`verify.sh` re-decodes every tile with a second LZW implementation that
shares no code with the first (prefix/suffix chain walk). It checks:

- the pinned range SHA-256 of every fetched TIF member (sources.tsv)
- SHA-256 equality with the samples
- the fill rule, in both directions
- shape and size
- min/max, valid min/max, and the zero and NoData counts
- nondegeneracy: at least max(10,000, 25% of the tile's cells) positive
  cells, at least 10,000 distinct values, and valid max above 65535 (the
  floors scale with shape because cropped edge tiles such as the 300x300
  R9_C27 are natural records too)
- duplicates
- the manifest totals

## Width honesty

The producer writes BitsPerSample=32, SampleFormat=1. Valid values reach
about 2.0e7 m3 per cell (R5_C11 max 20,312,961). In probes, 3.6% (R12_C14)
to 10.0% (R5_C11) of cells exceed 65535, and almost none exceed 2^24, so
the third byte is genuinely used and the fourth byte is used only by the
NoData sentinel. The per-tile `over_u16_fraction` and `over_u24_fraction` are
in the index.

## Output

- `samples/<id>/ghs_built_v_e2020_1km_u32/R<row>_C<col>.bin`: native-shape
  uint32 LE grid
- `index/<id>/samples.jsonl`: standard fields plus tile, shape, Mollweide
  origin, SHA-256, min/max, valid min/max, zero/NoData counts and
  fractions, distinct-value count, volume sum and upper-byte usage
