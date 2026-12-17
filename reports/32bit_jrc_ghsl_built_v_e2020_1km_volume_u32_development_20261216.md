# JRC GHSL GHS-BUILT-V E2020 1 km built-up volume uint32 development

## Outcome

Accepted `jrc_ghsl_built_v_e2020_1km_volume_u32` from the JRC Global Human
Settlement Layer GHS-BUILT-V R2023A V1-0 producer tiles: epoch 2020, 1000 m,
World Mollweide (ESRI:54009).

The family is the total built-up volume per 1 km cell (cubic metres), a
modelled geospatial raster stored natively as UInt32. It differs from the
accepted `jrc_ghsl_pop_e2020_1km_population_grid_f64` recipe:

| | This recipe | GHS-POP recipe |
|---|---|---|
| GHSL product | BUILT-V (built-up volume) | POP (residential population) |
| Unit | m³ | persons |
| Number type | integer | float |
| Width | 32-bit | 64-bit |

The earlier GHS-BUILT-S 100 m u16 candidate was rejected because its tiles
were 0.80–0.84 fill. This recipe uses a different product and resolution, and
the fill rule keeps that problem out.

No other built-volume or built-surface family exists, locally or downstream,
at any width. Novelty kind: `new_quantity`.

## Source and rights

- Product directory:
  `https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GHSL/GHS_BUILT_V_GLOBE_R2023A/GHS_BUILT_V_E2020_GLOBE_R2023A_54009_1000/V1-0/`
- Producer tiles: 375 zips, all last-modified 2024-09-24.
- Download: only the GeoTIFF member of each zip, fetched with an HTTP byte
  range. That is 98,434,895 bytes instead of 632,840,007 bytes of zips; the
  per-tile PDF and the 156 MB global zip are skipped.
- Integrity: JRC publishes no checksums. The SHA-256 of each fetched range was
  computed locally and pinned in `sources.tsv`. `download.sh` enforces these
  values and `verify.sh` re-checks them. Zip CRC32 and sizes come from the
  central directory and are checked on inflate.
- License: CC BY 4.0. The `copyright.txt` in the BUILT_V product directory
  says: "Any copyright and/or sui generis right on the dataset is licensed
  under the Creative Commons Attribution 4.0 International (CC BY 4.0)
  licence." `download.sh` re-fetches the file and fails if that sentence is
  missing.
- Citation: Pesaresi M., Politis P. (2023), GHS-BUILT-V R2023A,
  doi:10.2905/AB2F107A-03CD-47A3-85E5-139D8EC63283.

## Shape and conversion

Each natural record is one JRC producer tile. Tiles are 1000x1000 cells,
except tiles at the edge of JRC's processing domain, which JRC crops to
multiples of 100.

Conversion is pure standard-library Python:

1. Inflate the zip member and check its CRC32.
2. Parse the BigTIFF IFD and assert: BitsPerSample 32, SampleFormat 1, LZW,
   Predictor 1, GDAL_NODATA "4294967295", 1000 m pixel scale, Mollweide.
3. LZW-decode the 256x256 blocks and crop the edge blocks.
4. Write the tile as a row-major, little-endian uint32 grid at its native
   shape.

Values are copied bit-exactly:

- **Zero:** exact 0 (no built volume, including sea) is preserved in place.
- **NoData:** 0xFFFFFFFF is preserved in place. It occurs only as whole
  100x100 blocks outside JRC's processing domain.
- **Index statistics:** `min`/`max` include the NoData sentinel;
  `valid_min`/`valid_max` exclude it.

Selection uses the same rule as the accepted GHS-POP recipe: keep a tile only
if exact-0 plus NoData cells are at most 65% of its cells. Fill is computed
from the decoded values over all 375 tiles.

## Accepted output

- Candidate tiles: 375
- Kept tiles: 29
  - 23 full 1000x1000
  - 6 cropped: 1000x700, 600x500, 900x1000, 1000x500, 300x300, 600x1000
- Excluded tiles: 346
- Primary values: 26,090,000
- Primary bytes: 104,360,000
- Sample size: median 1,000,000 values; smallest 90,000 values (R9_C27)
- Fill: highest kept 0.6466; lowest excluded 0.6509 (R5_C18)
- Cells over the kept set:
  - 43.6% exact 0
  - 7.1% NoData
  - 7.6% above 65535
  - 4 cells above 2^24
- Valid maximum: 20,312,961 m³ (R5_C11)
- Distinct values per tile: 27,265 to 267,040
- Breadth (Strict v2): STRONG.
  - Nearest neighbour: `sofia_hawc_plus_raw_sq1_feedback_i32` (fdist 0.646,
    d_bf 0.317).
  - Best bruteforce ratio 3.54 with top op `zl.sparse_num`; gap to
    production −1.47%; mode share 0.574.
  - No redundant series, sibling clones, fill warnings or interleave
    warnings.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I re-ran `verify.sh` and it passed. It checks all 375 pinned
  range SHA-256 values, and its second LZW decoder matches every sample byte
  for byte. The pinned `range_sha256` column equals `download_ledger.tsv` for
  all 375 tiles.
- **Download script:** `download.sh` was last modified before the driver's
  download run, so the current script is the one that ran.
- **Third decoder:** I wrote an LZW and BigTIFF decoder from scratch. It
  reproduced R9_C27 and R7_C25 byte for byte, and the raw tags matched the
  claims.
- **Value inspection:**
  - Per-tile positive quantiles are heavy-tailed, as expected for built
    volume: medians 710–69,998 m³, maxima 5.5M–20.3M m³.
  - The R5_C11 argmax cell decodes to about 41.9°N, 87.8°W (the Chicago
    Loop).
  - Byte entropy on R5_C11: b0 7.28, b1 6.59, b2 0.85; byte 3 is used only by
    NoData. This is the producer's native UInt32, not a widened code and not
    a hollow u16.
  - Small values show a mod-5 bias from the model's sub-cell aggregation.
    Large values are uniform in their last digit, so there is no remap.
  - No duplicate samples. Tiles cover North America, Europe, Africa, the
    Middle East and South Asia, East Asia and South America.
- **Rights:** I read `copyright.txt` as fetched from the BUILT_V product
  directory; CC BY 4.0 covers the dataset objects. No credentials appear in
  any script.
- **Novelty:** checked with `novelty.py` for URL, terms, vocabulary and
  type/instrument/archive. `novelty.py` crashes on an unrelated recipe URL
  that contains brackets, so I ran the URL match through a wrapper that
  tolerates bad URLs.
  - The only URL overlap is the JRC host and path prefix shared with the
    GHS-POP f64 recipe.
  - The only term hit is the rejected BUILT-S 100 m u16 ledger entry.
- **Builder summary:** it gives the lowest excluded fill as 0.7047; the actual
  value is 0.6509 (R5_C18). The recipe files and `ingest_stats.json` are
  correct.
