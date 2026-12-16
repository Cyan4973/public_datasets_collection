# HydroSHEDS v1 Drainage Direction, 30 arc-second (uint8 D8 codes)

**Drainage direction (DIR)** from HydroSHEDS version 1 (WWF / USGS; Lehner et
al. 2008). For every 30-arc-second land cell (about 0.9 km at the equator),
DIR gives the direction of flow to the cell's steepest down-slope neighbour on
the hydrologically conditioned, river-burned HydroSHEDS surface. The producer
stores it as a **native uint8** ESRI D8 code (TechDoc v1.4 §5.3):

| code | 1 | 2 | 4 | 8 | 16 | 32 | 64 | 128 | 0 |
|---|---|---|---|---|---|---|---|---|---|
| direction | E | SE | S | SW | W | NW | N | NE | ocean outlet / inland sink |

The code is 2^k, with the azimuth k x 45 degrees clockwise from east, so a
value is a quantized flow azimuth on a 9-symbol power-of-two alphabet. TechDoc
§5.3: "All final outlet cells to the ocean are flagged with a value of 0 ...
In version 1.1 of HydroSHEDS, inland sinks also have the value 0."

The 30 s DIR is not resampled from the 3 s grid: TechDoc §3.6 describes a
dedicated upscaling (mean/min DEM aggregation, burning of the 3 s main-river
network, sink filling, then new D8 directions). Above 60°N, §3.7 says the DIR
comes from the HYDRO1k 15 s DEM blended with SRTM at 60°N.

This is the sibling of the accepted `hydrosheds_v1_flow_accumulation_30s_u32`
(ACC). ACC is *derived from* DIR (§3.8), but the two are different files and
different quantities: DIR holds the routing codes, ACC the upstream cell
counts. This recipe reuses the ACC decoder design (same tiled LZW GeoTIFF
container) at 8 bits per sample.

## Scope and natural record

- One sample per **core continental raster**, six in total:
  `af, as, au, eu, na, sa`, in that order, which is the same set as ACC. Each
  sample is one source GeoTIFF `hyd_<region>_dir_30s.tif`.
- The source has no finer natural record for this product and resolution:
  each region ships as one raster. The rasters are not tiled into smaller
  samples (collect, don't prepare).
- `ar` and `gr` (Arctic, Greenland) are left out. They lie entirely above
  60°N, so all their cells come from the HYDRO1k DEM rather than SRTM.
  **Caveat:** the core rasters `eu` (to 84°N), `na` (to 63°N) and `as` (to
  57°N) also reach above 60°N, so they contain some HYDRO1k-blended cells as
  well. The exclusion keeps the scope identical to the ACC sibling. It is not
  a claim that the six core rasters are purely SRTM.
- The recipe uses 30 s only. The 15 s and 3 s DIR products come from a
  different upscaling level and fall in a different run-length regime.
- Download: 6 zips, **66,424,567 bytes**. Each zip stores, uncompressed, the
  GeoTIFF and a copy of the TechDoc PDF.

| region | zip bytes | GeoTIFF bytes (CRC32) | raster (W x H) | upper-left corner | tiles | tiles touching land | ACC valid cells |
|---|---:|---|---|---|---:|---:|---:|
| af | 14,601,343 | 14,125,343 (5a581155) | 8880 x 8760 | 19 W, 38 N | 4830 | 2617 | 36,805,018 |
| as | 12,215,300 | 11,739,300 (91998fa6) | 11400 x 6840 | 57 E, 57 N | 4860 | 2343 | 30,269,829 |
| au | 7,179,698 | 6,703,698 (55a7966a) | 10320 x 9720 | 94 E, 25 N | 6156 | 1760 | 14,066,119 |
| eu | 12,603,455 | 12,127,455 (e8791ef7) | 11400 x 8640 | 25 W, 84 N | 6120 | 2676 | 31,985,951 |
| na | 10,475,242 | 9,999,242 (c825a508) | 10320 x 6960 | 138 W, 63 N | 4455 | 2095 | 25,670,141 |
| sa | 9,349,529 | 8,873,529 (09a49ad9) | 7320 x 8520 | 93 W, 15 N | 3886 | 1668 | 22,340,069 |

Raster sizes, origins, tile counts and land-tile counts match the ACC grids
exactly. The expected output is about 161,137,127 values (bytes), the ACC
valid-cell total. Build and verify fail if any region's DIR valid-cell count
is more than 1% away from the ACC count, which would point to a nodata or
crop bug.

## Homogeneity

All samples share one product (HydroSHEDS v1 DIR), one resolution (30 s), one
upscaling procedure, one code alphabet and one storage type (uint8). Only the
geography differs between regions. There is one primary series, a single
scalar component per cell, so there are no sibling series.

## Missing-value policy

Cells equal to `GDAL_NODATA = 255` (ocean, or outside the region's mask) are
**dropped**. All other cells are kept in raster row-major order: north to
south, and west to east within each row. Code 0 is a legitimate value (outlet
or sink) and is kept. Any byte outside {0,1,2,4,8,16,32,64,128,255} is fatal
in both build and verify.

The edge padding of the right and bottom tiles lies outside the raster. In
the real files it holds **0**, which is also a legal code, so it is cropped
by raster geometry before nodata removal. It is never filtered by value. Range
GETs of real right-edge and bottom-edge tiles (au, sa) confirmed that the
padding is 0. The ACC valid-count cross-check would catch leaked padding,
because it adds about 0.5-1.5 M cells per region.

## Conversion

1. `download.sh` fetches each zip with resumable curl
   (`-C - --speed-limit 1024 --speed-time 120`) into `.part`. Before renaming
   a zip into place, it checks:
   - the exact size, the Backblaze `x-bz-content-sha1`, and the SHA-256
     (pinned from the first download on 2026-12-16)
   - `scripts/hydrodir.py check-zip`:
     - exactly the member list `[hyd_<r>_dir_30s.tif, HydroSHEDS_TechDoc_v1_4.pdf]`,
       both stored, with pinned sizes and CRC32s, and `testzip()`
     - the GeoTIFF tags: BitsPerSample 8, SampleFormat 1, Compression 5,
       Predictor 1, 128 x 128 tiles, GDAL_NODATA "255", a 1/120-degree scale,
       and the pinned origin, size and tile count
     - a decode of the largest tile, which must contain only D8 codes and
       255, with at least six distinct directions

   It records the SHA-256 of each zip in `downloads/<id>/download_plan.tsv`.
2. `build.sh` runs the self-test first:
   - LZW round trips
   - five synthetic tiled 8-bit GeoTIFFs. They have non-multiple-of-tile
     sizes, out-of-alphabet junk padding (0x77), nodata, predictor 2,
     compression 1 and clear codes. Each is packed in a stored zip and run
     through the real region decoder.
   - three rasters with a planted invalid code, which must fail

   It then decodes the six rasters with a pure-Python TIFF-LZW decoder
   (MSB-first, 256 = clear, 257 = EOI, early change), checking that every
   tile is exactly 16,384 bytes. Tile rows are decoded in parallel
   (`HYDRODIR_WORKERS`, default min(24, nproc)), cropped, alphabet-checked
   and nodata-filtered. They are streamed in order to
   `samples/<id>/dir_30s_valid_cells_u8/hyd_<region>_dir_30s.bin`. The index
   is written to `index/<id>/samples.jsonl` with these extra fields: region,
   raster size, nodata_count, min/max code, per-code counts, dominant code
   and fraction, and sha256.
3. `verify.sh` runs `scripts/verify_hydrodir.py`, an **independent** decoder:
   - its own ZIP central-directory walk, with no `zipfile`
   - its own IFD reader, with its own tag checks
   - a prefix/suffix chain-walk LZW with a different bit reader
   - a per-cell raster walk

   It self-tests on synthetic inputs, then for each region it:
   - re-derives the valid-cell stream and compares it byte-for-byte with the
     sample
   - recomputes the member CRC32
   - re-checks valid and nodata counts against the index and ingest stats,
     and checks they are within 1% of the ACC counts
   - builds a 256-way histogram and requires only D8 codes, all eight
     directions present, and no code at 80% or more
   - re-checks the index fields, SHA-256 and the manifest totals

During authoring, both decoders matched byte-for-byte on ten real tiles
fetched by range GET: the three largest tiles plus a right-edge and a
bottom-edge tile for each of au and sa. `read_layout` with the pinned specs
passed on all six real IFDs. Mutation tests confirmed that the self-test
catches these bugs: no column crop, an off-by-one row crop, nodata kept, and
predictor 2 not undone.

Largest-tile code histograms from the authoring probe (16,384 cells each)
show all eight directions in comparable proportions. E/S/W/N (1/4/16/64) are
about 1.5-2x more frequent than the diagonals, which is typical of D8. 0
appears rarely except near sinks: the as tile holds 1,312 sinks.

## License

This recipe uses the same license and TechDoc as the accepted ACC sibling.
The HydroSHEDS Technical Documentation v1.4 is at
`https://data.hydrosheds.org/file/technical-documentation/HydroSHEDS_TechDoc_v1_4.pdf`
(sha256 `66d20ae9365c9c4a410a5af4bd27954ae6a736dce8f45f2fd1475f0fdfa407e4`,
re-fetched 2026-12-16). An identical copy ships inside every DIR zip. Its
section 7.1 says:

> All core data of HydroSHEDS version 1 (as described in this document and
> defined in Appendix A) are free for non-commercial and commercial use. ...

DIR is a core product (§5.3). Appendix A is a custom WWF license agreement,
not a CC license:

- §2.1.1 allows use and integration into Derivative Works.
- §2.1.2 states: "In no event shall Licensee license or distribute the
  Licensed Materials as a stand-alone product".
- Exhibit B requires an attribution statement.

This repository stores only the recipe. Training use falls under "use".
Redistributing the decoded rasters as a stand-alone dataset would not be
covered.

Required citation (TechDoc §7.2): Lehner, B., Verdin, K., Jarvis, A. (2008):
New global hydrography derived from spaceborne elevation data. Eos,
Transactions, AGU, 89(10): 93-94. Data available at https://www.hydrosheds.org.

## Novelty

- **Kind:** `new_quantity` within the geospatial-raster modality, from a
  source host already in the corpus.
- **Nearest family:** the 32-bit ACC sibling, which is a different file and
  quantity: heavy-tailed counts, about 51% ones.
- **Other evidence:** the screener found no local, registry or ledger entry
  for drainage direction.
- **Material:** DIR is a 9-symbol power-of-two code field with long
  same-direction runs along slopes. Codes switch at ridges and valleys.
- **Not yet checked:** byte-level redundancy against other 8-bit categorical
  rasters is for `zlsim.py` to decide after the build.

## Files

- `download.sh`, `build.sh`, `verify.sh`: the script contract. Logs go to
  `.data/logs/<id>/`.
- `scripts/hydrodir.py`: pins, the LZW codec, the TIFF parser, the region
  decoder, the self-test, check-zip and build.
- `scripts/verify_hydrodir.py`: the independent decoder and the verification.
- `discover.sh`, `scripts/probe_layout.py`: how the pins were resolved, using
  HEAD and small range GETs only.
