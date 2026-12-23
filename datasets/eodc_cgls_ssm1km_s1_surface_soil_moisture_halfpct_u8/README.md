# CGLS SSM1km V1.1.1 (Sentinel-1) relative surface soil moisture, native uint8 tile-days

Copernicus Global Land Service **Surface Soil Moisture 1 km** over Europe,
version **V1.1.1** (TU Wien change-detection retrieval from Sentinel-1 C-band
SAR IW VV backscatter), as mirrored by EODC on its anonymous public object
store. One sample = the complete 600 x 600 raster of one Equi7Grid EU 1 km T6
tile for one day, with the producer's native uint8 codes unchanged.

## Values (PUM CGLOPS1_PUM_SSM1km-V1 I1.30, tables 4 and 5)

| code | meaning |
|---|---|
| 0..200 | relative surface soil moisture = code x 0.5 % (degree of saturation, top few cm) |
| 241 | ExceedingMin (backscatter below the dry reference) |
| 242 | ExceedingMax (backscatter above the wet reference) |
| 251 | WaterMask |
| 252 | SensitivityMask (low sensitivity, e.g. dense forest, urban) |
| 253 | SlopeMask (extreme terrain slope) |
| 255 | no data (not retrieved / outside that day's Sentinel-1 swaths) |

Any other code is treated as an error by download, build and verify. All
codes, including masks and no data, stay in place: no remapping, no
extraction of masks into a separate stream.

## Source and selection

- Objects: `https://objectstore.eodc.eu:2222/swift/v1/AUTH_68e13833a1624f43ba2cac01376a18af/cgls_ssm_1km/<tile>/c_gls_SSM1km_<YYYYMMDD>0000_CEURO_S1CSAR_V1.1.1_EU1K0M_<tile>.tif`
  (the same hrefs as the STAC API collection `CGLS_SSM_1KM` at
  `https://stac.eodc.eu/api/v1/collections/CGLS_SSM_1KM`).
- The anonymous Swift listing (2026-12-23) holds 4,158 objects: 3,826 V1.1.1
  (52 tiles, 89 dates 2019-04-10..2022-04-04, 479.9 MB), 196 V1.0.1
  (2018-12..2019-02) and 136 V1.1.2 (3 dates). **Only V1.1.1 is used**, so
  the realized span is 2019-04..2022-04 (the V1.0.1 months of 2018-12..2019-02
  are a different model baseline and are excluded).
- `discover.sh` pages the listing and runs `scripts/select_items.py`, whose
  fixed rules produced the pinned `sources.tsv` (524 objects, 119,677,059
  bytes, 30 tiles):
  1. V1.1.1 names only;
  2. object size >= 160,000 bytes. This is a download-side coverage proxy:
     an all-nodata tile is 19,678 bytes, and probes showed 140-170 KB objects
     carry only 20-27 % retrieved SSM cells;
  3. tiles with >= 4 such objects;
  4. per tile, 20 target dates evenly spaced over 2019-04-01..2022-04-30;
     the nearest unused object per target (within one spacing, 55.8 days).
- Full-collection download (~480 MB of V1.1.1 COGs, ~1.38 GB decoded) would
  exceed the 1 GB output cap, hence this bounded, evenly spread subset.

## Content rule (build and verify)

A pinned tile-day is kept iff
- >= 25 % of its 360,000 cells carry a retrieved SSM value (0..200),
- its most frequent code covers < 80 % of cells (fill guard; 255 or 251 can
  dominate coastal or winter tile-days), and
- it has >= 50 distinct codes.

Skipped tile-days and their reasons are written to
`filtered/<id>/ingest_stats.json`. 103 of the 524 objects lie in the
160-175 KB band and 67 in 175-190 KB, where the 25 % threshold bites, so the
realized build keeps
**449 of 524 tile-days (161,640,000 bytes) over 27 tiles**; all 75 skips are
`ssm_fraction` 0.208..0.2498 < 0.25 (concentrated on southern-edge tiles such
as E048N006T6, E060N006T6, E072N006T6). Over the kept rasters 39.0 % of cells
are retrieved SSM codes and 47.9 % are no data (255).

## Decode

Classic little-endian TIFF with a GDAL COG ghost header; IFD 0 is 600 x 600,
uint8, 1 sample, LZW (Compression 5), **predictor 1** (predictor 2 is
rejected), palette photometric (the ColorMap only colours the codes), 256 x
256 tiles (3 x 3, padded to 768), GDAL_NODATA 255, Equi7 EU azimuthal
equidistant (centre 53 N, 24 E), 1,000 m pixels, tie point
`(E*100000, (N+6)*100000)` for tile `ExxxNyyyT6`. `scripts/ssm.py` checks all
of this plus GDAL block leaders/trailers, decodes each tile with a
pure-stdlib TIFF-LZW decoder (MSB-first 9..12-bit codes, early change,
leading Clear required, EOI required, exactly 65,536 bytes per tile), crops
to 600 x 600 and writes the raster row-major. The overview IFDs are ignored.

Self-test (runs before download, build and verify): the encoder's width
schedule is anchored to libtiff (first 10/11/12-bit codes at data codes 255,
767, 1791), round trips through a fast and an independent bit-serial decoder
(KwKwK, >4094-code streams with Clear, long runs), rejection of truncated,
over-long, trailing-garbage, old-style and invalid-code streams, and a
synthetic 3 x 3-tile GDAL-style COG with predictor-2, width-601,
bad-trailer and wrong-tie-point rejections. On 21 real probe files the two
decoders agreed byte-for-byte.

## Output

- `samples/<id>/relative_ssm_halfpct_u8/<tile>_<YYYYMMDD>.bin`: 360,000 raw
  uint8 values each, row-major (north to south, west to east).
- `index/<id>/samples.jsonl`: standard fields plus shape, tile, date, source
  object/MD5/SHA-256, raster SHA-256, min/max, SSM/no-data/flag cell counts,
  distinct codes, mode, mean SSM code.

## License

Copernicus Land Monitoring Service data policy (EU Delegated Regulation
1159/2013): free, full and open access for reproduction, distribution,
communication to the public, and adaptation/modification, with source
attribution (PUM section 4.5; https://land.copernicus.eu/en/data-policy).
Attribution: "Copernicus Service information 2019"; for modified products
"Contains modified Copernicus Service information 2019". The EODC STAC
collection licence field reads `other`; EODC redistributes the CGLS product
files unchanged.

## Known caveats

- No data (255) is a large share of most tile-days (one day's Sentinel-1
  swaths cover only part of a tile). This is the native daily product. The
  fill guard rejects tile-days where any single code reaches 80 %.
- Strict v2 neighbours to watch: `earthbigdata_s1_global_coherence_vv_coh12_u8`
  (also Sentinel-1 derived u8), and u8 rasters with large nodata runs.
- Scripts: `discover.sh` (documentation, not part of the run), `download.sh`,
  `build.sh`, `verify.sh`, `scripts/ssm.py`, `scripts/select_items.py`.
