# ArcticDEM v4.1 32 m mosaic: per-pixel date of the newest contributing stereo DEM (int16 days)

This recipe takes the native int16 `maxdate` layer of the Polar Geospatial
Center (PGC) ArcticDEM v4.1 mosaic. Each value is the acquisition date of the
newest SETSM stereo strip DEM (Maxar WorldView-1/2/3, GeoEye-1) kept for one
32 m mosaic pixel, counted in **integer days since 2000-01-01**. Each sample is
one whole mosaic tile: 3131 x 3131 pixels, 100 km x 100 km in EPSG:3413. It is
decoded from PGC's Cloud-Optimized GeoTIFF `<tile>_32m_v4.1_maxdate.tif` and
written unchanged as a raw row-major little-endian int16 raster.

- **What the values are.** STAC asset `maxdate` ("Max date", roles
  `metadata/date`, `data_type` int16, nodata 0). The values are ordinal time
  with real magnitude. Each raster is a set of patches of constant date
  shaped like strip footprints, with newer strips overprinting older ones.
  Realized valid range over the 46 tiles: 3371 to 7978 days (2009-03-25 to
  2021-11-04). 76% of valid pixels are dated 2020-2021 and 19% 2017-2019.
  Every valid value is above 255, so the 16-bit width is genuinely used.
- **Epoch (days since 2000-01-01), checked on every tile.** The build pins
  each tile's STAC `end_datetime`, which is the date of the newest strip in
  its `pgc:pairname_ids` / `meta.txt` list. That day must occur in the
  decoded raster, and at most 0.1% of pixels may carry a later date.
  - In 44 of the 46 tiles the raster maximum equals `end_datetime` exactly.
    Example: 16_40 has max 7531 = 2020-08-14 = `end_datetime`. Off the
    selection, 11_38 has max 7622 = 2020-11-13 = `end_datetime`.
  - The two exceptions hold a few pixels from a strip that is not in their
    `meta.txt`. 32_36 has 9 pixels at 7873 (2021-07-22), while its
    `end_datetime` is 2021-05-07. 71_49 has 377 pixels at 7883
    (2021-08-01), while its `end_datetime` is 2021-03-11. They are kept
    unchanged.
- **Value 0** means no contributing DEM: ocean, outside the land/ice
  footprint, or a coverage gap. It is also the GDAL nodata value. It is
  **kept in place**, so each sample is the full 2D raster with its row
  adjacency intact. Zeros are never dropped or remapped.
- **Why it is a primary series.** The date is a distinct published layer of
  the mosaic. It records when the surface described by each elevation was
  imaged, which matters for a changing cryosphere (glacier thinning, coastal
  erosion, thaw slumps). It is not a flag, categorical identifier or calendar
  decomposition, and it cannot be derived from the accepted sibling layers
  (`*_count.tif` uint8, `*_dem.tif` float32).
- **Scope.** Only the 32 m v4.1 maxdate layer is used. No REMA, no 2 m or
  10 m mosaics, no `mindate`, and no other layers. This is a single series.

## Source and license

- Bucket: `s3://pgc-opendata-dems/arcticdem/mosaics/v4.1/32m/`, read over
  anonymous HTTPS at `https://pgc-opendata-dems.s3.us-west-2.amazonaws.com/`.
  The listing of 2026-12-21 (28 pages) holds 2,485 `*_32m_v4.1_maxdate.tif`
  files (1.24 GB). They were last modified 2023-07-08, and their ETags are
  plain MD5s.
- License: CC BY 4.0, from the AWS Open Data registry entry
  `awslabs/open-data-registry/datasets/pgc-arcticdem.yaml`:
  `License: "[Creative Commons Attribution 4.0 International (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/)"`.
  The PGC STAC collection `arcticdem/mosaics/v4.1/32m.json` and every
  per-tile STAC item also carry `"license": "CC-BY-4.0"`. The source is the
  same as for the accepted recipes `pgc_arcticdem_v41_mosaic_dem_count_u8`
  and `pgc_arcticdem_v41_mosaic_dem_elevation_f32`.
- Required citation (PGC acknowledgement policy): Porter, C., Howat, I.,
  Noh, M.J., Husby, E., Khuvis, S., Danish, E., Tomko, K., Gardiner, J.,
  Negrete, A., Yadav, B., Klassen, J., Kelleher, C., Cloutier, M., Bakker,
  J., Enos, J., Arnold, G., Bauer, G., and Morin, P., 2023, "ArcticDEM -
  Mosaics, Version 4.1", https://doi.org/10.7910/DVN/3VDC4W, Harvard
  Dataverse, V1.
- Required acknowledgement: "DEMs provided by the Polar Geospatial Center
  under NSF-OPP awards 1043681, 1559691, 1542736, 1810976, and 2129685."

## Selection rule

The rule is implemented by `scripts/arcticdem_maxdate.py select` and
reproduced by `discover.sh`:

1. Sort the 2,485 maxdate keys by byte order.
2. Take indices 0, 44, 88, ..., 2464, which gives 57 candidates.
3. Keep the candidates whose PGC `density.txt` is at least 0.65, i.e. at
   most 35% nodata. This keeps **46 tiles**. The other 11 are coastal or
   edge tiles.
4. Require each decoded tile to pass the content checks listed below. All
   46 passed.

The count recipe used a stride of 32. This recipe uses 44 to keep the
primary output under 1e9 bytes: stride 32 would give 60 tiles x 19.6 MB =
1.18 GB.

- Download: 27,288,795 bytes.
- Output: 46 x 3131 x 3131 x 2 = **901,890,812 bytes**.

Keys, sizes, ETags, LastModified, densities and STAC `end_datetime` are
pinned in `sources.tsv`.

Full-resolution statistics, computed by decoding every pinned tile on
2026-12-21:
- the nodata fraction is at most 0.334 (34_16);
- the most frequent single value (zero included) fills at most 0.378 of a
  tile (64_30, 2021-02-28);
- each tile has at least 24 distinct values (38_16; 23_17 and 24_22 have
  28), and 20_47 has the most, 1,449;
- the decoded valid fraction matches PGC's 6-decimal density on every tile
  (largest difference 5e-7).

| tile | sorted index | COG bytes | PGC density | nodata frac | distinct | valid min..max | STAC end | top date (frac of tile) |
|---|---|---|---|---|---|---|---|---|
| 16_40 | 132 | 311,280 | 1.000 | 0.000 | 80 | 6300..7531 (2017-04..2020-08) | 2020-08-14 | 2020-02-25 (0.267) |
| 17_53 | 176 | 517,732 | 0.870 | 0.130 | 63 | 5347..7802 (2014-08..2021-05) | 2021-05-12 | 2021-04-29 (0.160) |
| 20_47 | 264 | 768,705 | 0.757 | 0.243 | 1449 | 4177..7598 (2011-06..2020-10) | 2020-10-20 | 2020-03-30 (0.093) |
| 21_68 | 308 | 1,012,289 | 0.909 | 0.091 | 133 | 3878..7978 (2010-08..2021-11) | 2021-11-04 | 2021-09-14 (0.137) |
| 23_17 | 352 | 542,584 | 0.915 | 0.085 | 28 | 6297..7783 (2017-03..2021-04) | 2021-04-23 | 2021-02-03 (0.171) |
| 24_22 | 396 | 662,467 | 0.966 | 0.034 | 28 | 6287..7779 (2017-03..2021-04) | 2021-04-19 | 2020-06-12 (0.175) |
| 26_27 | 484 | 377,985 | 0.988 | 0.012 | 34 | 6736..7805 (2018-06..2021-05) | 2021-05-15 | 2021-05-09 (0.146) |
| 27_25 | 528 | 423,774 | 0.843 | 0.157 | 30 | 7005..7805 (2019-03..2021-05) | 2021-05-15 | 2021-03-02 (0.356) |
| 29_15 | 616 | 756,155 | 0.890 | 0.110 | 46 | 5183..7805 (2014-03..2021-05) | 2021-05-15 | 2021-05-15 (0.206) |
| 29_71 | 660 | 1,049,598 | 0.920 | 0.080 | 96 | 3829..7913 (2010-06..2021-08) | 2021-08-31 | 2021-02-06 (0.103) |
| 30_64 | 704 | 727,048 | 0.961 | 0.039 | 61 | 4453..7799 (2012-03..2021-05) | 2021-05-09 | 2021-05-09 (0.157) |
| 31_44 | 748 | 404,854 | 0.964 | 0.036 | 161 | 5219..7545 (2014-04..2020-08) | 2020-08-28 | 2020-08-02 (0.336) |
| 32_36 | 792 | 362,087 | 0.990 | 0.010 | 65 | 5208..7873 (2014-04..2021-07) | 2021-05-07 | 2021-04-05 (0.147) |
| 34_16 | 880 | 510,623 | 0.666 | 0.334 | 34 | 6284..7795 (2017-03..2021-05) | 2021-05-05 | 2020-03-31 (0.109) |
| 35_08 | 924 | 582,921 | 0.994 | 0.006 | 73 | 4620..7856 (2012-08..2021-07) | 2021-07-05 | 2021-07-05 (0.202) |
| 36_10 | 968 | 704,397 | 0.988 | 0.012 | 70 | 3743..7739 (2010-04..2021-03) | 2021-03-10 | 2020-03-31 (0.083) |
| 37_11 | 1012 | 640,380 | 0.991 | 0.009 | 58 | 5068..7795 (2013-11..2021-05) | 2021-05-05 | 2021-02-08 (0.087) |
| 38_16 | 1056 | 526,809 | 0.957 | 0.043 | 24 | 6080..7806 (2016-08..2021-05) | 2021-05-16 | 2021-02-21 (0.191) |
| 39_74 | 1100 | 515,903 | 0.972 | 0.028 | 36 | 4199..7741 (2011-07..2021-03) | 2021-03-12 | 2019-01-23 (0.193) |
| 41_16 | 1144 | 511,387 | 0.963 | 0.037 | 62 | 5605..7779 (2015-05..2021-04) | 2021-04-19 | 2021-03-14 (0.153) |
| 42_74 | 1188 | 553,664 | 0.902 | 0.098 | 51 | 3744..7950 (2010-04..2021-10) | 2021-10-07 | 2021-10-07 (0.130) |
| 44_17 | 1232 | 432,273 | 0.994 | 0.006 | 58 | 5181..7800 (2014-03..2021-05) | 2021-05-10 | 2020-05-19 (0.203) |
| 45_65 | 1276 | 487,519 | 0.978 | 0.022 | 38 | 4461..7168 (2012-03..2019-08) | 2019-08-17 | 2017-08-17 (0.187) |
| 47_10 | 1320 | 737,726 | 0.967 | 0.033 | 113 | 4820..7784 (2013-03..2021-04) | 2021-04-24 | 2020-10-30 (0.136) |
| 49_68 | 1408 | 588,721 | 0.981 | 0.019 | 67 | 4565..7782 (2012-07..2021-04) | 2021-04-22 | 2017-07-31 (0.093) |
| 52_08 | 1496 | 704,201 | 0.868 | 0.132 | 104 | 4845..7796 (2013-04..2021-05) | 2021-05-06 | 2020-03-14 (0.108) |
| 53_08 | 1540 | 568,579 | 0.891 | 0.109 | 71 | 4589..7791 (2012-07..2021-05) | 2021-05-01 | 2020-09-10 (0.259) |
| 54_10 | 1584 | 745,821 | 0.904 | 0.096 | 79 | 4197..7778 (2011-06..2021-04) | 2021-04-18 | 2020-04-11 (0.126) |
| 55_11 | 1628 | 614,744 | 0.965 | 0.035 | 52 | 4484..7777 (2012-04..2021-04) | 2021-04-17 | 2020-02-11 (0.168) |
| 57_69 | 1760 | 641,328 | 0.997 | 0.003 | 75 | 3371..7951 (2009-03..2021-10) | 2021-10-08 | 2021-01-29 (0.152) |
| 58_64 | 1804 | 558,927 | 0.996 | 0.004 | 70 | 4499..7729 (2012-04..2021-02) | 2021-02-28 | 2021-02-28 (0.182) |
| 59_62 | 1848 | 529,157 | 0.989 | 0.011 | 66 | 4449..7796 (2012-03..2021-05) | 2021-05-06 | 2020-03-10 (0.158) |
| 60_56 | 1892 | 541,407 | 0.988 | 0.012 | 50 | 5195..7801 (2014-03..2021-05) | 2021-05-11 | 2020-08-19 (0.143) |
| 61_47 | 1936 | 403,540 | 0.995 | 0.005 | 32 | 6785..7789 (2018-07..2021-04) | 2021-04-29 | 2020-08-22 (0.219) |
| 62_39 | 1980 | 580,249 | 0.968 | 0.032 | 32 | 5965..7797 (2016-05..2021-05) | 2021-05-07 | 2021-05-06 (0.203) |
| 63_34 | 2024 | 937,120 | 0.814 | 0.186 | 37 | 6290..7806 (2017-03..2021-05) | 2021-05-16 | 2021-05-02 (0.121) |
| 64_30 | 2068 | 540,353 | 0.986 | 0.014 | 46 | 5631..7729 (2015-06..2021-02) | 2021-02-28 | 2021-02-28 (0.378) |
| 65_28 | 2112 | 493,183 | 0.994 | 0.006 | 66 | 5178..7800 (2014-03..2021-05) | 2021-05-10 | 2021-03-27 (0.138) |
| 66_28 | 2156 | 395,004 | 0.991 | 0.009 | 44 | 5785..7800 (2015-11..2021-05) | 2021-05-10 | 2021-04-05 (0.210) |
| 67_28 | 2200 | 478,348 | 0.995 | 0.005 | 56 | 4779..7797 (2013-01..2021-05) | 2021-05-07 | 2021-05-03 (0.210) |
| 68_30 | 2244 | 688,582 | 0.994 | 0.006 | 73 | 3721..7799 (2010-03..2021-05) | 2021-05-09 | 2019-04-23 (0.118) |
| 69_34 | 2288 | 603,597 | 0.985 | 0.015 | 48 | 5372..7788 (2014-09..2021-04) | 2021-04-28 | 2021-04-28 (0.190) |
| 70_41 | 2332 | 705,901 | 0.960 | 0.040 | 86 | 4782..7742 (2013-02..2021-03) | 2021-03-13 | 2021-02-15 (0.118) |
| 71_49 | 2376 | 697,450 | 0.999 | 0.001 | 81 | 4693..7883 (2012-11..2021-08) | 2021-03-11 | 2020-04-10 (0.141) |
| 73_26 | 2420 | 523,833 | 0.898 | 0.102 | 74 | 4420..7788 (2012-02..2021-04) | 2021-04-28 | 2021-04-28 (0.106) |
| 76_24 | 2464 | 628,590 | 0.970 | 0.030 | 110 | 4653..7800 (2012-09..2021-05) | 2021-05-10 | 2020-06-29 (0.110) |

## Scripts

- `scripts/arcticdem_maxdate.py` (pure stdlib) **imports** rather than
  copies the following from the accepted sibling
  `datasets/pgc_arcticdem_v41_mosaic_dem_count_u8/scripts/arcticdem_count.py`:
  - the BigTIFF IFD parser;
  - the GDAL block leader/trailer reader;
  - the fast LZW decoder and the bit-serial reference LZW decoder;
  - the LZW encoder used by the self-test.

  It finds the sibling by walking up from its own directory, so it works
  from both `staging/` and `datasets/`. It does not write `__pycache__`
  into the sibling, and it logs the sibling's sha256 during the build. It
  re-pins the layout to int16 (258=16, 339=2, 259=5, 317=1, 512 x 512
  tiles, `GDAL_NODATA` 0) and decodes 2-byte samples.

  The self-test runs before every download, build and verify. It covers:
  - the sibling's own self-test;
  - a 16-bit synthetic BigTIFF COG written by an independent writer, with
    signed values (negatives and values above 255), edge tiles and an
    overview IFD, decoded by both decoders;
  - rejection of unsigned, 8-bit, nodata -9999 and wrong-size layouts;
  - the epoch arithmetic;
  - positive and negative cases of the STAC epoch check.
- `discover.sh` is for audit only and is never called by the other scripts.
  It runs the listing, fetches the stride candidates' `density.txt`, STAC
  items and maxdate COGs into a scratch directory (about 27 MB), applies
  `select`, and prints `sources.tsv`.
- `download.sh` runs the self-test, a liveness range GET, and for each tile:
  - a HEAD check of the pinned size and ETag;
  - a resumable `curl -C - --retry 10 --speed-limit 1024 --speed-time 120`
    into a `.part` file;
  - then exact size, MD5 = ETag, the int16 layout check, and an LZW decode
    of the first and last block, which must contain no negative value and
    no valid date outside 2557..8612 days (2007-01-01..2023-07-31).

  SHA-256s go to `downloads/<id>/download_plan.tsv`.
- `build.sh` decodes IFD 0 of each tile in parallel (about 0.6 s per tile).
  It writes `samples/<id>/arcticdem_32m_dem_maxdate_days_i16/<tile>.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`, which
  includes the full per-tile value histograms.
- `verify.sh` does the following:
  - re-decodes every tile and requires byte equality;
  - re-decodes 12 tiles per image, all four corners included, with the
    bit-serial reference LZW decoder;
  - recounts zeros, negatives, min and max with `struct.iter_unpack`;
  - re-checks SHA-256/MD5, index fields, manifest totals and all content
    rules.

Build and verify fail if:
- the layout deviates, or there is an LZW or leader/trailer error;
- any value is negative;
- any valid value falls outside 2557..8612;
- a tile has more than 35% nodata;
- one value fills 80% or more of a tile;
- a tile has fewer than 6 distinct values;
- the valid fraction differs from PGC's density by more than 0.03;
- the STAC epoch check fails;
- two rasters are duplicates;
- the totals differ from the manifest.

## Caveats

- **Provenance-type layer.** Maxdate describes when the data was acquired,
  so it is per-pixel lineage, like the accepted sibling count layer. It is
  argued as primary because it is a real time coordinate with magnitude and
  ordering. A judge could still classify it as metadata.
- **Extremely compressible.** The rasters are large patches of constant
  value with tens to about 1,400 distinct dates per tile. Strict v2 gate on
  the full 46-sample build:
  - verdict `STRONG`, `best_bf` about 1,530x (top op `zl.range_pack`),
    production gap -3.73%, mode share 0.386;
  - nearest family `tum_rgbd_depth_u16` at fdist 0.47 (d_bf 5.0), then
    `power_global_intensity` at 0.55 and `appl_windspeed` at 0.66;
  - the accepted `usgs_lcmap_conus_v13_scstab_spectral_stability_days_u16`
    is not among the 10 nearest (fdist > 0.80);
  - no clones, no fill or interleave warnings.

  An earlier probe run on 6 tiles gave `best_bf` about 2,675x and the same
  nearest family.
- **Dependency on the sibling recipe.** This recipe needs the accepted
  `pgc_arcticdem_v41_mosaic_dem_count_u8` recipe directory to be present. If
  that recipe is moved or removed, the self-test fails immediately with a
  clear message.
