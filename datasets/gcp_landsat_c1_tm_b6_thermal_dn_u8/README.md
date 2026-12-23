# Landsat-5 TM Collection-1 L1TP band 6 thermal-infrared DN (uint8)

Seventeen complete Landsat-5 Thematic Mapper **band 6** (thermal infrared,
10.40-12.50 um) scene rasters from USGS Collection 1 Level-1 **L1TP Tier 1**
products, as stored in the Google Cloud public bucket
`gcp-public-data-landsat`. Each sample is one scene's band-6 GeoTIFF decoded
to raw `uint8`, in row-major order (north row first, west column first) on the
30 m north-up UTM product grid, with the USGS fill value 0 kept in place
outside the rotated scene footprint.

- Quantity: top-of-atmosphere thermal radiance as the calibrated, quantized
  8-bit DN (QUANTIZE_CAL 1..255). Radiance = 0.055375 x DN + 1.18243
  W/(m2 sr um) and brightness temperature = 1260.56 / ln(607.76 / L + 1) K.
  These constants are identical in all 17 MTLs and are recorded per sample
  in the index. They are not applied.
- Native thermal detectors are 120 m. USGS cubic-convolution resampled them
  to the 30 m grid (`GRID_CELL_SIZE_THERMAL = 30.00`,
  `RESAMPLING_OPTION = CUBIC_CONVOLUTION`), so the rasters are smooth, with
  low-amplitude neighbour differences.
- Output: 17 samples, 985,858,807 bytes. One series,
  `tm_b6_thermal_dn_u8`, with role primary and representation
  native_numeric.
- Download: 34 objects, 128,657,540 bytes (17 B6.TIF plus 17 MTL.txt).

## Scope and selection rule

The scope is fixed: 17 WRS-2 path/rows chosen for contrasting thermal regimes,
each with its own target calendar months. `discover.sh` (metadata only, run on
2026-12-22) did the following for each site:

1. Listed `LT05/01/PPP/RRR/` through the GCS JSON API.
2. Kept only product directories named `LT05_L1TP_PPPRRR_*_01_T1`
   (Landsat-5 TM, Collection 1, L1TP, Tier 1). L1GS/L1GT products, Tier 2,
   Landsat-4 TM and Landsat-7 ETM+ (`B6_VCID_1/2`) are excluded by
   construction.
3. Kept the products acquired in the target months.
4. Read every candidate's MTL (736 in total), validated it, and took the
   product with the lowest `CLOUD_COVER`, then the highest `SUN_ELEVATION`,
   then the product id. `CLOUD_COVER` must be 10 or less.

The result is pinned in `sources.tsv`: product id, MTL fields, and the size,
GCS `md5Hash` and generation of both objects. `download.sh` only consumes that
file. Collection 1 is deprecated by USGS, so any change to the objects is
fatal.

| site | path/row | landscape | product | date | cloud % | lines x samples | candidates |
|---|---|---|---|---|---|---|---|
| colorado_desert | 038/037 | Lower Colorado River / Sonoran desert, Arizona-California (33.2N 114.2W) | LT05_L1TP_038037_20070609_20160907_01_T1 | 2007-06-09 | 0.0 | 6941 x 7811 | 49 |
| great_basin | 040/034 | Great Basin ranges and playas, Nevada (37.5N 116.0W) | LT05_L1TP_040034_20110125_20160901_01_T1 | 2011-01-25 | 0.0 | 7091 x 7961 | 30 |
| cascades | 046/027 | Puget Sound and Cascade Range glaciers, Washington (47.4N 121.9W) | LT05_L1TP_046027_19920810_20160928_01_T1 | 1992-08-10 | 0.0 | 7251 x 7911 | 45 |
| fezzan_sahara | 186/041 | Fezzan sand seas and plateaus, Sahara, Libya (27.4N 15.7E) | LT05_L1TP_186041_20110430_20180312_01_T1 | 2011-04-30 | 0.0 | 7011 x 7901 | 46 |
| amazon_manaus | 231/062 | Amazon rainforest and rivers near Manaus, Brazil (2.9S 60.6W) | LT05_L1TP_231062_20110831_20161007_01_T1 | 2011-08-31 | 0.0 | 6951 x 7911 | 79 |
| saskatchewan_boreal | 037/021 | Boreal forest and lakes, Saskatchewan (55.9N 104.2W) | LT05_L1TP_037021_20010719_20161211_01_T1 | 2001-07-19 | 2.0 | 7541 x 8111 | 41 |
| alaska_north_slope | 076/011 | Arctic coastal tundra and thaw lakes, North Slope, Alaska (69.6N 153.1W) | LT05_L1TP_076011_19950821_20160927_01_T1 | 1995-08-21 | 5.0 | 8241 x 8651 | 19 |
| iowa_cropland | 026/031 | Corn Belt cropland, Iowa (41.8N 93.0W) | LT05_L1TP_026031_20060704_20160909_01_T1 | 2006-07-04 | 0.0 | 7211 x 7981 | 35 |
| central_australia | 102/076 | Arid ranges and sand plains, Northern Territory, Australia (23.1S 134.3E) | LT05_L1TP_102076_20101024_20161012_01_T1 | 2010-10-24 | 0.0 | 6961 x 7971 | 23 |
| himalaya | 141/040 | High Himalaya and Tibetan plateau, Nepal-China (28.9N 85.6E) | LT05_L1TP_141040_19931111_20170116_01_T1 | 1993-11-11 | 1.0 | 7131 x 7851 | 25 |
| patagonia | 231/093 | Northern Patagonian Andes and ice fields, Chile-Argentina (47.5S 72.2W) | LT05_L1TP_231093_20110220_20161010_01_T1 | 2011-02-20 | 3.0 | 7521 x 8401 | 30 |
| sahel | 195/051 | Sahel savanna and cropland, Burkina Faso (13.0N 1.5W) | LT05_L1TP_195051_20101104_20161012_01_T1 | 2010-11-04 | 0.0 | 6921 x 7901 | 23 |
| paris_basin | 199/026 | Paris basin cropland and city, France (48.9N 2.3E) | LT05_L1TP_199026_20040608_20161201_01_T1 | 2004-06-08 | 0.0 | 7391 x 8121 | 83 |
| everglades | 015/042 | Everglades wetland and Miami, Florida (26.0N 80.4W) | LT05_L1TP_015042_19930329_20160929_01_T1 | 1993-03-29 | 0.0 | 7031 x 7751 | 75 |
| gobi | 131/030 | Gobi desert steppe, Inner Mongolia (43.2N 105.3E) | LT05_L1TP_131030_19990903_20161218_01_T1 | 1999-09-03 | 0.0 | 7271 x 7931 | 37 |
| sanjiang_winter | 113/027 | Frozen Sanjiang plain and Amur forests, Heilongjiang-Russia (47.4N 134.6E) | LT05_L1TP_113027_20060228_20161123_01_T1 | 2006-02-28 | 0.0 | 7341 x 8101 | 61 |
| highveld | 170/078 | Highveld grassland and Johannesburg, South Africa (26.0S 28.5E) | LT05_L1TP_170078_20040731_20161201_01_T1 | 2004-07-31 | 0.0 | 7081 x 7971 | 35 |

The sample count is limited by the 1 GB cap: each scene is 54-71 MB decoded,
and records are not tiled. The 17 scenes total 985.9 MB.

## Decoding

`scripts/tm_b6_tiff.py` is a pure-stdlib reader. It handles a classic
little-endian TIFF with exactly one IFD: uint8, one sample, SampleFormat 1,
BlackIsZero, Compression 5 (LZW), Predictor 2, and 256 x 256 tiles. It rejects
BigTIFF, big-endian files, strip layouts, extra IFDs and other sample formats.

- TIFF-LZW: codes are MSB-first, 9 to 12 bits with early change; ClearCode is
  256 and EOI is 257.
- Predictor 2 is undone per tile row as a running byte sum mod 256.
- Edge tiles are cropped to ImageWidth/ImageLength.

The self-test (run by download.sh and build.sh) round-trips synthetic tiles
through an independent reference LZW encoder. It covers the KwKwK case, 12-bit
growth, ClearCode at 4094, forced clears, edge crops, both predictors and
rejection cases.

`scripts/tm_b6_independent.py` is a second decoder written separately and used
by verify.sh. It uses a prefix-chain string table, a different bit reader, and
undoes the predictor on the stitched rows.

**Overlong LZW tiles.** A probe scene (LT05_L1TP_038037_20100124, not in
the pinned set) has one tile whose code stream continues for 5 bytes past
the full 65,536-byte tile and has no EOI. The first 65,536 bytes are
continuous with both neighbouring tiles. Both decoders follow libtiff, the
reader that GDAL and USGS use: decoding stops when the tile buffer is full.
Such tiles are counted per sample as `overlong_lzw_tiles`. A stream that ends
before the tile is full is always fatal. In the pinned build, 4 of the 17
scenes (amazon_manaus, iowa_cropland, central_australia, highveld) have
exactly one such tile each, out of about 900 tiles per scene; the
independent decoder in verify.sh reproduces every sample byte for byte.

## Missing values and checks

Fill 0 stays in place. DN 1 and DN 255 (the calibration floor and ceiling)
are kept. The footprint edge is serrated by TM scan lines, so zeros and DN-1
pixels occur up to about 90 px inside each row's non-fill run. build.sh and
verify.sh apply the same per-scene bounds:

- raster size equals MTL `THERMAL_LINES` x `THERMAL_SAMPLES`
- at least 1,000,000 valid pixels
- fill fraction between 0.10 and 0.60
- at least 16 distinct DN values
- valid DN within QUANTIZE_CAL 1..255
- DN 255 and DN 1 each at most 20% of valid pixels
- mean |horizontal neighbour difference| / std at most 0.6
- fill inside the footprint core (more than 128 px from the run ends) on at
  most 1% of rows

On the probe scenes, 0 rows had fill in the core. verify.sh also:

- re-decodes every B6 independently and byte-compares it with its sample
- recomputes the histogram with a different method
- re-reads the MTL with a plain regex
- checks the index schema and the manifest totals

## Rights

The USGS distributes Landsat as public domain imagery. The grant documents,
also relied on by the accepted `mpc_landsat_c2_l1_mss_dn_u8` recipe, are:

- the USGS-managed AWS Open Data Registry entry "USGS Landsat": "There are
  no restrictions on Landsat data downloaded from the USGS; it can be used
  or redistributed as desired."
- the USGS data policy, Public Imagery section: "public domain (such as
  Landsat or ASTER) ... may be used, shared, transferred, or redistributed
  without restriction".

usgs.gov returned HTTP 403 to curl on 2026-12-22. download.sh therefore
requires at least one grant document to pass a phrase check before any raster
transfer, and records sha256 receipts. It also captures the Google Cloud
public-datasets page, which names the bucket as USGS/NASA Landsat Collection
1, as provenance. Attribution: "Landsat imagery courtesy of the U.S.
Geological Survey."

## Novelty

The local corpus has Landsat MSS reflective DN (`mpc_landsat_c2_l1_mss_dn_u8`,
a different instrument and bands, 60 m) and Statlog MSS. It has no
thermal-infrared satellite band raster at any width.

An early Strict v2 gate run (2026-12-22) used 3 decoded probe scenes: 038/037
2010-01, 046/027 2009-03 and 026/031 2009-07. Two of them were cloudy and none
is in the pinned set. Results:

- verdict STRONG
- nearest family fdist 0.34 (noaa_goes_abi_flood_dcom_water_detection_u8),
  no clones
- production gap -24.7%, top op `zl.delta_int`, best ratio 7.26

Final Strict v2 run on the 17 built scenes (`zlsim.py gate`, 2026-12-22):

- verdict STRONG, no redundant series, no sibling clones, no fill warning
- nearest family fdist 0.342 (`fmi_radar_ppi_vrad_u8`), then 0.354
  (`noaa_goes_abi_flood_dcom_water_detection_u8`); every neighbour is above
  the 0.15 threshold
- production gap -19.1%, top op `zl.delta_int`, best ratio 6.05

None of the screener's watch-list neighbours (MSS DN, THEMIS IR, MODIS
emissivity, FLIR frames) appears among the nearest families.

## Files

- `discover.sh`: how `sources.tsv` was resolved (metadata only; not run by
  download.sh)
- `sources.tsv`: the pinned scenes and objects
- `download.sh`: rights capture, then resumable curl of B6.TIF and MTL.txt,
  validated by size, md5, MTL check and full decode
- `build.sh`: decodes to `samples/<id>/tm_b6_thermal_dn_u8/<site>__<product>_B6.bin`
  and writes the index `index/<id>/samples.jsonl`, plus
  `filtered/<id>/ingest_stats.json`
- `verify.sh`: independent re-derivation and checks
- `scripts/`: `tm_b6_tiff.py`, `tm_b6_independent.py`, `mtl.py`,
  `select_scenes.py`, `rights_check.py`
