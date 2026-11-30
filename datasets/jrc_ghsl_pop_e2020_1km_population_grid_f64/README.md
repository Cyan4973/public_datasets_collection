# JRC GHSL GHS-POP R2023A, epoch 2020, 1 km population grid (float64)

Native float64 residential-population estimates (persons per 1 km x 1 km cell,
World Mollweide ESRI:54009, epoch 2020) from the JRC Global Human Settlement
Layer GHS-POP R2023A V1-0 producer tiles. One sample is one producer tile: a
1000 x 1000 row-major little-endian float64 grid (8,000,000 bytes).

## Source and license

- Product directory:
  `https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GHSL/GHS_POP_GLOBE_R2023A/GHS_POP_E2020_GLOBE_R2023A_54009_1000/V1-0/`
  (375 tile zips under `tiles/`, all last-modified 2024-09-24)
- `copyright.txt` in that directory: "(c) European Union, 1995-2026 ... Any
  copyright and/or sui generis right on the dataset is licensed under the
  Creative Commons Attribution 4.0 International (CC BY 4.0) licence. Reuse is
  allowed provided appropriate credit is given and any changes are indicated."
  `download.sh` re-fetches it and fails if the CC BY 4.0 sentence is gone.
- Citation: Schiavina M., Freire S., Carioli A., MacManus K. (2023): GHS-POP
  R2023A - GHS population grid multitemporal (1975-2030). European Commission,
  JRC. doi:10.2905/2FF68A52-5B5B-4A22-8F40-C41DA8332CFE

## Scope (one product only)

GHS-POP R2023A V1-0, epoch E2020, 1000 m, ESRI:54009. Other epochs
(near-duplicates of the same cells), resolutions, the EPSG:4326 variants, and
the UInt32 GHS-BUILT layers are excluded.

Selection, in two deterministic steps:

1. **Candidate set (pinned in `sources.tsv`)**: the 80 of 375 tile zips whose
   exact HTTP Content-Length is at least 2,621,440 bytes (2.5 MiB). Every zip
   holds the same 1.42 MB PDF and 134 KB XLSX, so zip size tracks the size of
   the LZW-compressed GeoTIFF, which in turn tracks the number of populated
   cells (about 7-8 TIF bytes per positive cell in probes). The next smaller
   zip is 2,588,274 bytes. Smaller tiles hold less than about 15% populated
   cells (ocean, ice, desert) and could not pass step 2.
2. **Fill rule (applied at build, re-checked by verify)**: a tile is kept only
   if exact-0 cells plus -200 NoData cells make up at most 65% of its
   1,000,000 cells. Population grids are zero-heavy by nature. At the
   screener's suggested 60%, only 17 of the 80 candidates qualified, which is
   below the ~20-sample guidance. The sorted fill fractions just above 60%
   are 0.611, 0.619, 0.626, 0.641, 0.643, 0.646, then 0.656, 0.672, and so
   on, so the threshold was set to 0.65. That keeps 23 tiles (maximum kept
   fill 0.646) and excludes 57. Across the kept output, 40.0% of cells are
   exact 0, 10.0% are NoData and 50.0% are positive. Per-tile zero/NoData
   fractions are in `samples.jsonl`. The excluded tiles with their fill
   fractions are in `filtered/<id>/ingest_stats.json`. Build fails if fewer
   than 20 tiles remain.

## Download

`download.sh` does not fetch whole zips. Each zip stores the GeoTIFF as its
first member at offset 0, so an HTTP range `0..range_bytes-1` (range_bytes =
local-header offset of the second member, read from the central directory)
returns exactly the GeoTIFF local header and deflate stream: 172,511,801 bytes
instead of 297,294,618. Validation per tile: exact length, local-header
name, sizes and CRC32 equal to the pinned central-directory values, complete
inflate with matching CRC32, and TIFF assertions (BigTIFF or classic,
little-endian, 1000x1000, BitsPerSample=64, SampleFormat=3, Compression=5
LZW, Predictor=1, 256x256 tiles, GDAL_NODATA=-200, 1000 m pixel scale). The
SHA-256 of each range is pinned in `sources.tsv` (`range_sha256`, filled
from the first download on 2026-11-30) and enforced; it is also written to
`downloads/<id>/download_ledger.tsv`.

`discover.sh` documents how `sources.tsv` was produced: listing, then HEAD,
then a 4 KiB tail range per zip. It is not part of the pipeline.

## Conversion

`scripts/ghsl_pop.py` (pure standard library):

- inflate the member, parse the IFD (classic 42 or BigTIFF 43), read
  TileOffsets/TileByteCounts (LONG or LONG8)
- TIFF LZW decode each 256x256x8-byte block (MSB-first, 9-12-bit codes,
  Clear 256, EOI 257, early change); each block must decode to exactly
  524,288 bytes
- copy the in-image part of each block into the 1000x1000 frame; the right and
  bottom edge blocks are cropped to 232 columns/rows
- values are copied bit-exactly; there is no rescaling and no narrowing

Missing values: -200 NoData and 0 cells are preserved in place. NaN, inf, or
any negative value other than -200 is fatal.

`build.sh` first runs a synthetic self-test: LZW round trips including table
resets, then classic and BigTIFF 300x270 rasters with padded 256x256 edge
blocks. `verify.sh` re-decodes every tile with a second LZW implementation
that shares no code with the first (prefix/suffix chain walk). It checks
SHA-256 equality with the samples, the value policy, the fill rule (both
directions), min/max, nondegeneracy (at least 100,000 positive cells and
10,000 distinct values per tile), duplicates, and the manifest totals.

## Width honesty

The producer writes BitsPerSample=64, SampleFormat=3. Across the 23 kept
tiles, 9.2% of positive values are exactly representable in float32 (per tile
4.1% to 20.6%). Most values carry full double mantissas (for example
883.8202252499759). The per-tile `positive_f32_exact_fraction` is recorded in
the index. Exact 0 and -200 cells are trivially float32-exact.

## Output

- `samples/<id>/ghs_pop_e2020_1km_f64/R<row>_C<col>.bin`: 1000x1000 float64 LE
- `index/<id>/samples.jsonl`: standard fields plus tile, SHA-256, min/max,
  zero/NoData fractions, distinct-value count, population sum and
  float32-exact share
