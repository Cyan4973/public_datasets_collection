# GEBCO_2026 Type Identifier (TID) grid — int8 source-type codes

The GEBCO_2026 Grid is the 2026 global 15-arc-second terrain model for ocean and
land, compiled by the Nippon Foundation–GEBCO Seabed 2030 Project and held at
BODC. Alongside the elevation grid, GEBCO publishes a **Type Identifier (TID)**
grid on the same lattice. For each cell it gives the code of the data type
behind that cell's depth or elevation. This recipe collects that TID raster as
native signed 8-bit integers.

- **Source**: CEDA archive copy of the BODC GEBCO_2026 release,
  `https://dap.ceda.ac.uk/bodc/gebco/global/gebco_2026/type_identifier_grid/geotiff/gebco_2026_tid_geotiff.zip`
  (96,150,976 bytes, Last-Modified 2026-04-22, all eight tiles).
- **Catalogue**: <https://catalogue.ceda.ac.uk/uuid/fb236c93aa574cb9b5154db45dfdd784>
- **Citation**: GEBCO Bathymetric Compilation Group 2026 (2026): The GEBCO_2026
  Grid - a continuous terrain model for oceans and land at 15 arc-second
  intervals. NERC British Oceanographic Data Centre.
  doi:10.5285/4f68d5c7-45eb-f999-e063-7086abc036fa

## Licence

- `00README_catalogue_and_licence.txt` (fetched and checked by `download.sh`):
  "Use of these data is covered by the following licence(s):
  http://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/
  When using these data you must cite them correctly using the citation given
  on the catalogue record." (OGL v3.)
- The same README ends with a boilerplate "Access: Please contact the CEDA
  helpdesk for access to these data". The catalogue record contradicts it:
  "Access rules: Public data: access to these data is available to both
  registered and non-registered users." The files are served anonymously over
  HTTPS with no login.
- `GEBCO_Grid_terms_of_use.pdf`, shipped inside the zip: "The GEBCO Grid is
  placed in the public domain and may be used free of charge … Users are free
  to: Copy, publish, distribute and transmit The GEBCO Grid; Adapt The GEBCO
  Grid; Commercially exploit The GEBCO Grid … Users must: Acknowledge the source
  … Not use The GEBCO Grid in a way that suggests any official status or that
  GEBCO, or the IHO or IOC, endorses any particular application … Not mislead
  others or misrepresent The GEBCO Grid or its source." The GDAL metadata of
  every TIFF repeats "The GEBCO Grid is placed in the public domain and may be
  used free of charge." The grid is not for navigation.

## What a value means

Codes come from the TIFF's own GDAL metadata (`NC_GLOBAL#comment`,
`tid#flag_values`):

| group | codes |
|---|---|
| land | 0 |
| direct measurement | 10 singlebeam, 11 multibeam, 12 seismic, 13 isolated sounding, 14 ENC sounding, 15 lidar, 16 optical, 17 combination of direct methods |
| indirect | 40 satellite-gravity predicted, 41 interpolated, 42 chart contours, 43 ENC contours, 44 gridded soundings guided by gravity, 45 airborne-gravity predicted, 46 grounded-iceberg draft |
| other (2026 additions) | 47 grounded Argo float, 48 animal-borne data loggers |
| pre-generated / unknown | 70 pre-generated grid, 71 unknown source, 72 steering points |
| nodata | 127 (`_FillValue`, `GDAL_NODATA`) |

The codes are categorical, so their magnitude carries no meaning. They are
ordered by decade, though: 1x direct, 4x indirect, 7x pre-generated or unknown.
The raster shows long runs of 40/41 (open ocean) and 0 (land), crossed by narrow
ship-track ribbons of 10/11, with coastal and regional patches of 14–17, 44 and
70. Because the rasters are so run-heavy, the zip deflates each 466.7 MB tile to
6.9–15.4 MB.

## Scope and sample boundaries

GEBCO issues the TID as one global grid or as **eight 90°×90° GeoTIFF tiles**
of 21600×21600 cells. A tile is the smallest record GEBCO issues, so each
sample is one complete tile: 466,560,000 int8 values in raster order (rows
north to south, cells west to east). No cell is cropped, dropped or reordered.

Only **two** tiles fit under the 1,000,000,000-byte cap (2 × 466,560,000 =
933,120,000 bytes). Tiles are not split, because natural records are kept
whole. The protocol's soft guidance of about 5 samples is therefore not met.
The material is large, not thin.

Tile choice rule: take the two zip members with the largest deflated size,
which are the most heterogeneous tiles:

| tile | deflated bytes | role |
|---|---|---|
| `n90.0_s0.0_w-90.0_e0.0` | 15,442,224 | selected: North Atlantic, eastern North America, Greenland/Arctic sector (dense multibeam) |
| `n0.0_s-90.0_w90.0_e180.0` | 14,450,615 | selected: Indonesia/Australia, SW Pacific, Antarctic sector (IBCSO code-70 regime) |
| `n0.0_s-90.0_w-90.0_e0.0` | 12,458,189 | not taken |
| `n0.0_s-90.0_w-180.0_e-90.0` | 12,413,248 | not taken |
| `n90.0_s0.0_w-180.0_e-90.0` | 12,010,754 | not taken |
| `n0.0_s-90.0_w0.0_e90.0` | 11,061,765 | not taken |
| `n90.0_s0.0_w90.0_e180.0` | 11,025,512 | not taken |
| `n90.0_s0.0_w0.0_e90.0` | 6,932,942 | not taken (59.6% land) |

### Per-code mix (author-phase estimate)

The estimate was made with `scripts/probe_tile_mix.py`, which reads every 180th
row (120 rows per tile) by HTTP range requests on the loose tiles. No tile has a
code at or above the 80% fill threshold. The highest share is 59.6% (land, in
the unselected n90 w0 e90 tile).

| tile | estimated shares (sampled rows) |
|---|---|
| n90 w-90 e0 (selected) | 0: 29.6%, 40: 28.2%, 11: 21.9%, 41: 9.8%, 17: 6.8%, 70: 1.4%, 44: 1.0%, 16: 0.7%, 10: 0.5%, 12/42/43/15/72/13/14/47/71: <0.1% each |
| n0 w90 e180 (selected) | 40: 28.9%, 70: 24.8%, 11: 16.7%, 41: 13.9%, 0: 10.9%, 17: 1.8%, 10: 0.9%, 45: 0.9%, 44: 0.4%, 16: 0.3%, 12: 0.3%, 15: 0.2%, 42/14/72/48/13/47: <0.1% each |
| n90 w-180 e-90 | 40: 31.1%, 0: 26.3%, 11: 22.7%, 41: 17.2%, 44: 1.3%, 17: 1.0%, … |
| n90 w0 e90 | 0: 59.6%, 41: 15.7%, 40: 11.0%, 11: 7.7%, 17: 4.8%, … |
| n90 w90 e180 | 0: 36.8%, 40: 26.2%, 11: 18.6%, 41: 15.9%, 17: 1.6%, … |
| n0 w-180 e-90 | 40: 52.5%, 11: 16.5%, 70: 13.3%, 41: 12.9%, 17: 2.3%, 45: 1.4%, … |
| n0 w-90 e0 | 40: 30.8%, 11: 17.7%, 0: 16.1%, 41: 16.0%, 70: 15.7%, 17: 1.8%, … |
| n0 w0 e90 | 40: 40.4%, 70: 23.4%, 11: 12.4%, 41: 11.0%, 0: 10.4%, 17: 1.5%, … |

The exact full-tile histograms are written to the index (`code_counts`) and
to `filtered/<id>/ingest_stats.json` at build time, and are reproduced below
after the build.

### Per-code histogram (realized, from build)

Exact counts over all 466,560,000 cells of each emitted tile (build of
2026-12-21, re-derived independently by `verify.sh`). Neither tile contains a
nodata (127) cell. Code 46 (grounded-iceberg draft) is absent from both, and
43 is absent from the southern tile. Each tile has 18 distinct codes.

| code | n90 w-90 e0 | share | n0 w90 e180 | share |
|---|---:|---:|---:|---:|
| 0 land | 137,749,990 | 29.5246% | 50,659,275 | 10.8580% |
| 10 singlebeam | 2,311,227 | 0.4954% | 4,542,717 | 0.9737% |
| 11 multibeam | 104,894,390 | 22.4825% | 78,509,778 | 16.8274% |
| 12 seismic | 424,899 | 0.0911% | 1,188,277 | 0.2547% |
| 13 isolated sounding | 3,493 | 0.0007% | 9,630 | 0.0021% |
| 14 ENC sounding | 3,860 | 0.0008% | 86,968 | 0.0186% |
| 15 lidar | 41,598 | 0.0089% | 671,591 | 0.1439% |
| 16 optical | 3,398,188 | 0.7283% | 1,537,134 | 0.3295% |
| 17 combination direct | 32,283,643 | 6.9195% | 8,422,287 | 1.8052% |
| 40 gravity predicted | 129,132,019 | 27.6775% | 134,645,035 | 28.8591% |
| 41 interpolated | 44,523,169 | 9.5429% | 64,568,508 | 13.8393% |
| 42 chart contours | 177,714 | 0.0381% | 175,105 | 0.0375% |
| 43 ENC contours | 14,702 | 0.0032% | 0 | 0 |
| 44 soundings guided by gravity | 5,382,802 | 1.1537% | 2,036,814 | 0.4366% |
| 45 airborne gravity | 0 | 0 | 4,071,936 | 0.8728% |
| 47 Argo float | 715 | 0.0002% | 669 | 0.0001% |
| 48 animal-borne loggers | 0 | 0 | 19,009 | 0.0041% |
| 70 pre-generated grid | 6,206,874 | 1.3303% | 115,394,653 | 24.7331% |
| 71 unknown | 1,553 | 0.0003% | 0 | 0 |
| 72 steering points | 9,164 | 0.0020% | 20,614 | 0.0044% |
| 127 nodata | 0 | 0 | 0 | 0 |

The dominant code holds 29.52% (code 0) and 28.86% (code 40) respectively, far
below the 80% fill threshold. The author-phase row-sampled estimate matched
these figures to within about 0.6 percentage points.

## Pipeline

- `download.sh` does the following:
  1. Fetches the licence README and checks that it still cites OGL v3.
  2. Fetches the zip with resumable curl (`-C -`, stall-based
     `--speed-limit/--speed-time`, `.part` then rename).
  3. Checks the size and the pinned sha256
     (`90720c74c0702fd8763d8eb8a23b1c0c6c024c38fef93742bbccafddba2f307d`).
  4. Runs `scripts/gebco_tid.py check-download`, which:
     - runs the parser self-test;
     - requires the exact 10-member central directory (8 tifs plus 2 PDFs)
       with pinned sizes and CRC32;
     - decompresses every member and checks its CRC32;
     - parses the TIFF IFD of the 2 selected tiles;
     - rejects any cell outside `{0,10-17,40-48,70-72,127}`, a code at or
       above 80% fill, fewer than 6 codes, or a tile missing either the direct
       or the indirect group.
- `build.sh` (local only) does the following:
  1. Runs the self-test of the generic TIFF reader on synthetic TIFFs. These
     cover StripByteCounts as SHORT or LONG, RowsPerStrip 1/4/7 with partial
     last strips, shuffled strip file order, the IFD before or after the
     data, plain and zip-wrapped files, and rejection of Compression 5,
     16-bit, unsigned and wrong dimensions.
  2. Writes each tile's strips at their row positions, giving one `.bin` per
     tile.
  3. Writes `index/<id>/samples.jsonl` with the tile, origin, CRC, sha256,
     histogram, nodata count and min/max.
- `verify.sh` (local only, independent code) does the following:
  1. Walks the zip with struct and raw-inflates the member.
  2. Parses the IFD itself and checks the GeoTIFF tie point and pixel scale
     against the tile's declared origin.
  3. Compares every strip byte for byte with the sample.
  4. Re-checks the code set, histograms, nodata counts, regime sanity,
     sha256, distinct samples and the manifest totals.

Missing values: nodata 127 is kept in place in build and verify alike, and its
count is recorded per tile.

## Novelty

The corpus already has bathymetry: NOAA BlueTopo elevation f32, multibeam
soundings and topobathy lidar classification/intensity. All of these hold
depths or point attributes, not a provenance raster. No recipe or registry
entry references GEBCO or `dap.ceda.ac.uk/bodc/gebco`. The closest categorical
8-bit rasters are ESA WorldCover land cover, HydroSHEDS D8 directions and
cloud-type codes. Those come from different generation processes. This
material is a data-source mask made of ship-track ribbons on gravity-predicted
background, with a distinct run structure. Whether it is distinct on bytes is
for the Strict v2 gate to decide.
