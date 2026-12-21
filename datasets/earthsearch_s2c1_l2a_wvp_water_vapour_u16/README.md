# Sentinel-2 C1 L2A Sen2Cor Water Vapour (WVP, 20 m), uint16

Draft `uint16` recipe. Each sample is one complete 5490x5490 Sen2Cor
water-vapour grid (20 m pixels) from a Sentinel-2 Collection-1 Level-2A
product. That is the ESA `WVP_20m` layer, published by Element84 Earth Search
as the `wvp` asset `WVP.tif`. Values are raw uint16 counts: count x 0.001 is
the total-column water vapour in cm (precipitable water, g/cm2), and 0 is
nodata. There are 16 samples from 16 MGRS tiles in 16 climate-zone sites,
acquired August 2024 to April 2025, all from processing baseline 05.11.

The recipe decodes typed raster values. It does not keep GeoTIFF bytes. The
build parses IFD0 of each COG, inflates the 121 Deflate tiles, undoes the
16-bit horizontal predictor 2, crops the padded edge tiles, and writes the
uint16 grid row-major (y, x), little-endian, with no value changes.

## Run

```bash
bash staging/earthsearch_s2c1_l2a_wvp_water_vapour_u16/download.sh   # 756,505,542 bytes, 16 COGs
bash staging/earthsearch_s2c1_l2a_wvp_water_vapour_u16/build.sh
bash staging/earthsearch_s2c1_l2a_wvp_water_vapour_u16/verify.sh
```

`DATA_DIR` (default `.data`) is honoured. Logs go to
`$DATA_DIR/logs/earthsearch_s2c1_l2a_wvp_water_vapour_u16/`.

## Source and license

- Collection: Earth Search `sentinel-2-c1-l2a`, processing baseline 05.11
  only. Baseline 05.10 ends in mid-2024. Every 2024-08..2025-05 item sampled
  during authoring was 05.11, and the query also pins
  `s2:processing_baseline == "05.11"`. The recipe does **not** use the v1
  `sentinel-2-l2a` collection: its WVP is a 10980x10980 2x2
  nearest-neighbour copy of the same 20 m field. Assets are in the public
  bucket `e84-earth-search-sentinel-data` (us-west-2; no account or
  payment needed), fetched over anonymous HTTPS.
- License: [Legal notice on the use of Copernicus Sentinel Data and Service
  Information](https://sentinel.esa.int/documents/247904/690755/Sentinel_Data_Legal_Notice).
  On 2026-12-21 the STAC collection JSON had `license: proprietary` and
  linked exactly this notice as `rel=license`. Quote: "EU law grants free
  access to Copernicus Sentinel Data and Service Information for the purpose
  of the following use in so far as it is lawful: (a) reproduction;
  (b) distribution; (c) communication to the public; (d) adaptation,
  modification and combination with other data and information". The
  accepted sibling `earthsearch_s2c1_l2a_snow_probability_u8` relies on the
  same grant chain.
- Attribution: **Contains modified Copernicus Sentinel data 2024-2025.**

## Pinned resources and selection

`sources.tsv` pins, for each scene: item ID, site, climate label, MGRS tile,
acquisition time, platform, processing baseline, centroid, cloud and water
percentages, the producer's GDAL header statistics (nonzero min, max, mean
and stddev), byte size, SHA-256 and the exact URL. The SHA-256 is the STAC
`file:checksum` multihash with its `1220` prefix stripped. `download.sh` does
not use a live STAC search. It checks size, SHA-256, the TIFF magic, the
exact TIFF layout and the pinned header statistics.

Two documentation scripts resolved the plan on 2026-12-21. Neither is run by
the recipe.

1. `scripts/discover.py` uses 16 fixed site points, one per climate regime.
   For each point it runs one STAC search on `sentinel-2-c1-l2a` with these
   filters: intersects the point, 2024-08-01..2025-05-31,
   `s2:processing_baseline == "05.11"`, `eo:cloud_cover < 10`,
   `s2:nodata_pixel_percentage == 0`. It keeps the first 50 results by cloud
   cover.
2. `scripts/select_plan.py` applies these rules:
   - Keep `s2:water_percentage < 5`. Water and dark pixels receive the
     Sen2Cor retrieval default, so land-dominated tiles are preferred.
   - Per site, take the lowest-cloud item. Ties go to lower water %, then to
     the earlier date.
   - Read the COG header with a 4 KB range request and require
     `STATISTICS_VALID_PERCENT == 100` and `STATISTICS_MEAN >= 100`
     (0.1 cm).

The 16 sites come from a first list of 18. Two sites were dropped to keep the
primary output under 1 GB (16 x 60,280,200 bytes):

- `tibet_plateau`: its best scene, S2C_T45SXS_20241217, is a winter scene at
  5 km altitude with header mean 26.8 counts (0.027 cm). It sits at the
  retrieval floor, which is a degenerate regime.
- `arabia_najd`: a third hot desert, after the Sahara and the Red Centre.

Two site points were moved off swath edges (Thailand and the Red Centre
returned no full-footprint scenes at first). The Finland site was replaced by
Komi taiga because Finland's lakes put every candidate over 5 % water.

| item | site | climate | lat | lon | cloud % | water % | header min-max (counts) | header mean |
|---|---|---|---|---|---|---|---|---|
| S2A_T13UCU_20241008T181330_L2A | canada_saskatchewan | Dfb/Dfc boreal plains | 52.74 | -107.15 | 0.000 | 3.23 | 24-4579 | 1077.5 |
| S2A_T14SMH_20241023T172538_L2A | us_great_plains | BSk/Cfa continental plains | 38.35 | -99.52 | 0.000 | 0.14 | 35-3502 | 1337.0 |
| S2A_T30SVJ_20240909T110928_L2A | iberia_meseta | Csa Mediterranean | 39.25 | -3.52 | 0.000 | 0.20 | 81-2718 | 950.3 |
| S2A_T32RKQ_20240805T102314_L2A | sahara_algeria | BWh hot desert | 26.61 | 6.54 | 0.000 | 0.00 | 213-2007 | 1222.3 |
| S2A_T39VWJ_20241015T080222_L2A | russia_komi_taiga | Dfc subarctic boreal | 61.73 | 52.04 | 0.006 | 0.49 | 17-1318 | 283.8 |
| S2A_T48PUC_20250325T034108_L2A | thailand_isan | Aw tropical savanna | 15.78 | 103.65 | 0.001 | 0.81 | 795-4903 | 2823.2 |
| S2A_T52KHU_20241108T012241_L2A | australia_red_centre | BWh hot desert | -23.97 | 132.49 | 0.000 | 0.00 | 184-3345 | 1936.7 |
| S2B_T19GDK_20250406T143418_L2A | patagonia_steppe | BSk cold steppe | -45.65 | -69.58 | 0.007 | 3.73 | 25-5012 | 821.5 |
| S2B_T20LNN_20240802T142713_L2A | amazon_rondonia | Am tropical monsoon forest/pasture | -11.35 | -62.50 | 0.001 | 0.02 | 632-4124 | 2478.6 |
| S2B_T22LFH_20240913T133156_L2A | cerrado_goias | Aw tropical savanna | -15.87 | -49.55 | 0.001 | 0.02 | 31-4067 | 1660.8 |
| S2B_T31PDR_20241218T101507_L2A | sahel_niger | BSh hot semi-arid | 13.98 | 2.58 | 0.073 | 0.36 | 45-2369 | 572.0 |
| S2B_T32UNB_20250403T103147_L2A | central_europe | Cfb temperate oceanic | 50.95 | 9.78 | 0.004 | 0.21 | 17-2921 | 618.5 |
| S2B_T34KHB_20241023T083056_L2A | kalahari_botswana | BSh hot semi-arid | -21.26 | 24.42 | 0.000 | 0.08 | 462-2715 | 1273.8 |
| S2B_T42UWU_20240920T061936_L2A | kazakh_steppe | BSk cold semi-arid | 48.26 | 69.74 | 0.000 | 0.19 | 63-3424 | 979.0 |
| S2B_T43QGV_20250209T052942_L2A | deccan_india | Aw/BSh monsoon plateau | 17.58 | 77.40 | 0.000 | 2.32 | 525-3813 | 2003.0 |
| S2B_T52LHJ_20241007T012920_L2A | australia_top_end | Aw tropical savanna | -14.94 | 132.30 | 0.000 | 0.00 | 575-4948 | 2614.4 |

Scene means range from 284 (0.28 cm, boreal October) to 2823 counts
(2.8 cm, Thailand pre-monsoon). Every grid uses the high byte. The unit,
scale, grid and processor are the same for every sample.

## Decode

`scripts/wvp_cog.py` is a pure-stdlib reader that accepts only this layout:

- little-endian classic TIFF, 5490x5490
- 16-bit unsigned (SampleFormat 1), 1 sample
- Deflate (8), predictor 2
- 512x512 tiles (121)
- `GDAL_NODATA` "0"

Every tile must inflate to exactly 524,288 bytes. Predictor 2 is undone as a
running sum of uint16 samples, modulo 2^16, along each tile row. The last
tile row and column are cropped (5490 = 10x512 + 370). Output is little-endian.

`build.sh` first runs `scripts/selftest_decoder.py`. It builds a synthetic
5490x5490 uint16 TIFF with this layout, junk in the edge padding, and extreme
values that force wrap-around deltas, and checks a byte-exact round trip. It
also checks that a truncated file, a predictor-1 file and an 8-bit file are
rejected.

During authoring, the decoder was also run on two interior tiles (indices 40
and 80, fetched by range request) of every selected scene. Values matched the
header ranges, there were no zeros, there were 650-2,000 distinct values per
two tiles, and the mode share was 0.004-0.127. The verifier's independent
decoder matched `wvp_cog` byte-for-byte on the synthetic file.

## Value policy

- Values are raw counts of 0.001 cm. 0 is GDAL nodata.
- All selected products have `s2:nodata_pixel_percentage == 0` and a header
  `VALID_PERCENT` of 100, so zeros are not expected. Any zero present is kept
  as stored, and more than 0.1 % zeros is fatal.
- **Retrieval default.** Sen2Cor assigns a per-scene default value to pixels
  where the band-ratio retrieval does not apply (water, very dark targets,
  some cloud). This value is the grid's mode and lies within a few counts of
  the scene mean. For example, the card's probe tile had mode 2809 and header
  mean 2809.9. In the authoring probe tiles the mode share was 0.4-12.7 %,
  highest in Patagonia and Komi. It is kept as stored, because it is the
  product's value. The mode value, its share and `mode - mean` for each
  sample are recorded in `ingest_stats.json`.
- Build and verify both require:
  - zero share at most 0.001
  - at least 200 distinct values
  - mode share at most 0.50
  - decoded nonzero min and max equal to the header `STATISTICS_MINIMUM` and
    `STATISTICS_MAXIMUM`
  - nonzero mean within 1e-6 of `STATISTICS_MEAN`
  - nonzero stddev within 1e-3 of `STATISTICS_STDDEV`
  - no duplicate grids
- `verify.sh` re-decodes every source with its own TIFF, Deflate and
  predictor code (it does not import `wvp_cog`). It compares the result
  byte-for-byte with the sample, then checks the index, the manifest totals
  and `ingest_stats.json`.

## Output

- 16 samples x 30,140,100 values x 2 bytes = 964,483,200 bytes of primary
  uint16, under the 1 GB cap.
- `$DATA_DIR/samples/earthsearch_s2c1_l2a_wvp_water_vapour_u16/s2c1_l2a_wvp_20m_water_vapour_u16/<item_id>.u16le`
- `$DATA_DIR/index/earthsearch_s2c1_l2a_wvp_water_vapour_u16/samples.jsonl`
- `$DATA_DIR/filtered/earthsearch_s2c1_l2a_wvp_water_vapour_u16/ingest_stats.json`

## Caveats

- Same archive as two accepted recipes, different asset and quantity.
  `earthsearch_s2c1_l2a_snow_probability_u8` is the 8-bit snow probability
  from the same collection. `sentinel2_l2a_reflectance_cogs_u16` holds the
  16-bit surface reflectance bands from the older collection. WVP is a
  separate retrieved geophysical variable in its own file. The registry,
  the pipeline ledger and the accepted manifests have no water-vapour or
  precipitable-water raster family.
- Strict v2 on the built output (2026-12-21, verdict OK, no fill, sibling
  or interleave warnings). Best depth-3 OpenZL ratio is 2.29 with top op
  `zl.delta_int`, and gap_pct is +0.11. The nearest neighbours by features
  are `sentinel1_grd_measurement_u16` (fdist 0.203; bruteforce not cached,
  so no d_bf) and `darpa_ih_bbswir_ingaas_frames_u16` (fdist 0.208).
  Against the second one compression is effectively the same: d_bf 0.0008
  and c_top3 0.0017. It is not a clone only because fdist is above the 0.15
  threshold. Other neighbours: `tr_ood:bbswir_dn_u16` at fdist 0.240 and
  `tr_ood:sbu_chest_cr_pixel_u16` at fdist 0.303.
- The field is smooth. Sen2Cor retrieves it over spatial windows, so expect
  long near-constant runs and small deltas: in the probe tiles 17-28 % of
  horizontal deltas were zero. The image-wide retrieval default adds a
  second repeated value.
- Only 16 samples fit under the cap, because each natural record is
  60.3 MB. The records are not cropped or sharded.
- Seasons differ by site, because each site takes its clearest scene in the
  window. That varies the absolute level naturally without changing the
  regime.
