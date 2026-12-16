# ESA CCI Biomass v6.0: forest above-ground biomass, epoch 2020, 100 m tiles (uint16 Mg/ha)

One primary series, `esacci_biomass_v6_agb_2020_100m_mg_per_ha_u16`. Each
sample is one complete 10° × 10° tile of the ESA Climate Change Initiative
**Biomass** v6.0 **MERGED** above-ground biomass (AGB) map for epoch
**2020**. The tile is 11250 × 11250 pixels at 1/1125° (~100 m). Its native
`uint16` AGB values (Mg/ha) are decoded from the LZW GeoTIFF and written in
row-major order (north to south, west to east) as raw little-endian bytes.

| | |
|---|---|
| Tiles | N00W070 (0–10°S, 70–60°W: central Amazon), N10E020 (10°N–0, 20–30°E: Central African Republic / DR Congo), N30E100 (30–20°N, 100–110°E: Yunnan, Guangxi, Myanmar, Laos, northern Vietnam) |
| Samples | 3 (one per continent) |
| Values per sample | 126,562,500 (11250 × 11250) |
| Primary bytes | 759,375,000 (3 × 253,125,000) |
| Download | 490,357,487 bytes of tiles, plus two licence artefacts (~111 KB) |

## Source and license

- Archive: CEDA (NERC EDS), the CCI Open Data Portal host:
  `https://dap.ceda.ac.uk/neodc/esacci/biomass/data/agb/maps/v6.0/geotiff/2020/`.
  The directory holds 598 `.tif` files: 299 AGB tiles and 299 `AGB_SD` tiles.
  Sizes and MD5s come from the `data.ceda.ac.uk/...?json` listing (see
  `discover.sh`).
- Catalogue record: https://catalogue.ceda.ac.uk/uuid/95913ffb6467447ca72c4e9d8cf30501,
  **DOI 10.5285/95913ffb6467447ca72c4e9d8cf30501**.
- **Access is anonymous.** The 00README says "Please contact the CEDA
  helpdesk for access to these data", but that is CEDA boilerplate. The
  files are served over HTTPS by `dap.ceda.ac.uk` without registration:
  plain unauthenticated curl GETs and range requests return HTTP 200/206.
  The CEDA catalogue API record says
  `accessCategory = "unrestricted access"` and
  `licenceClassifications = "open use permitted"`.
- `00README_catalogue_and_licence.txt` (933 bytes, SHA-256 `1cbebaf2…9d46`):
  "Use of these data is covered by the following licence(s):
  https://artefacts.ceda.ac.uk/licences/specific_licences/esacci_biomass_terms_and_conditions_v2.pdf
  When using these data you must cite them correctly using the citation given
  on the catalogue record."
- The terms PDF (110,335 bytes, SHA-256 `f1364032…ceb5`), operative text
  verbatim (extracted from its content streams):
  > The CCI datasets held on the CCI Open Data Portal may be used by any user
  > for any purpose, with the following terms and conditions:
  > 1) Users of the CCI data are required to acknowledge the ESA Climate
  > Change Initiative and the Biomass CCI project together with the
  > individual data providers if the data are used in a presentation or
  > publication. Please also cite any relevant dataset DOIs (see example
  > citation text below).
  > 2) Users of the CCI data are encouraged to interact with the CCI programme
  > on use of the products, and to provide a copy of all reports and
  > publications using the dataset. An offer of co-authorship should be
  > considered, if the CCI data constitute a major component of a scientific
  > publication.
  > 3) Intellectual property rights (IPR) in the CCI data lie with the
  > researchers and organisations producing the data.
  > 4) Liability: No warranty is given as to the quality or the accuracy of
  > the CCI data or its suitability for any use. […]

  The only obligation is **attribution** (clause 1), plus the disclaimer
  (clause 4). Nothing restricts commercial use, redistribution or derived
  works. These are the same terms as the accepted
  `esacci_sm_combined_daily_soil_moisture_f32` recipe (with Soil Moisture
  replaced by Biomass).
- Each GeoTIFF's GDAL metadata carries
  `license = "ESA CCI Data Policy: free and open access"`.
- `download.sh` fetches the 00README and the PDF on every run and fails if
  either one changed, so that a changed licence gets re-reviewed. The PDF's
  Last-Modified was 2026-12-07 at authoring.
- **Required attribution / citation:** acknowledge the ESA Climate Change
  Initiative and the Biomass CCI project, and cite:
  Santoro, M.; Cartus, O. (2025): ESA Biomass Climate Change Initiative
  (Biomass_cci): Global datasets of forest above-ground biomass for the years
  2007, 2010, 2015, 2016, 2017, 2018, 2019, 2020, 2021 and 2022, v6.0. NERC
  EDS Centre for Environmental Data Analysis, 17 April 2025.
  https://doi.org/10.5285/95913ffb6467447ca72c4e9d8cf30501

## Values

- AGB is the oven-dry mass of the woody parts (stem, bark, branches, twigs)
  of all living trees, excluding stump and roots, in Mg/ha. It is retrieved
  from ALOS-2 PALSAR-2 (L-band) and Sentinel-1 (C-band) SAR backscatter by
  BIOMASAR-L / BIOMASAR-C and then merged (history: v202410).
- The GeoTIFF layout, checked by download, build and verify: classic
  little-endian TIFF with a single IFD. One band, `uint16` (BitsPerSample 16,
  SampleFormat 1). LZW compression, Predictor 1, RowsPerStrip 1, so there are
  11,250 strips of ~7–16 KB. EPSG:4326, ModelPixelScale 1/1125°, ModelTiepoint
  at the tile's upper-left corner. There is **no** GDAL_NODATA tag and no
  scale or offset.
- Range-probed strips (6 rows from each of 9 bands spread over the tile,
  607,500 values per tile):

  | tile | zero share | max | distinct | mean of non-zero |
  |---|---|---|---|---|
  | N00W070 | 3.5% | 550 | 525 | 263 |
  | N10E020 | 7.7% | 650 | 640 | 167 |
  | N30E100 | 22.7% | 393 | 390 | 79 |

  Realized full-tile statistics (build 2026-12-15, every pixel; also in
  `filtered/<id>/ingest_stats.json`):

  | tile | zero share | max | distinct | mean of non-zero |
  |---|---|---|---|---|
  | N00W070 | 4.43% | 602 | 588 | 260.5 |
  | N10E020 | 7.47% | 710 | 706 | 173.8 |
  | N30E100 | 22.82% | 431 | 432 | 77.7 |

  Build took about 2.3 min and verify about 3 min for all three tiles. Other tiles probed and not chosen: N00E010 (Gabon/Congo) 42.1%
  zeros, N60E100 (boreal Siberia) 22.3%, N50W080 (NE USA / SE Canada) 23.5%,
  N60W130 (British Columbia) 27.6%, S10W060 39.1%, N00W060 9.3%.

## Missing values

- The files declare no nodata value, and 0 is a real value: no woody
  biomass (non-forest, water, bare land). **Every pixel is kept**, zeros
  included, and nothing is removed or replaced.
- Fatal in both build and verify:
  - any value ≥ 10000 Mg/ha (it would mean an undeclared sentinel such as
    65535);
  - a constant tile;
  - a zero share above 60%;
  - fewer than 200 distinct values;
  - a strip that does not decode to exactly 22,500 bytes before its EOI code;
  - any mismatch in structure or geo-reference.

## Conversion

For each tile, for each row r = 0..11249: LZW-decode strip r (the TIFF
variant: MSB-first 9–12-bit codes, early change, Clear = 256, EOI = 257)
into 22,500 bytes, which are 11,250 little-endian `uint16` pixels. The rows
are concatenated, so the sample is the full raster. Pixel (r, c) is centred
at latitude `UL_lat − (r + 0.5)/1125` and longitude `UL_lon + (c + 0.5)/1125`.
The TIFF is little-endian and Predictor is 1, so the decoded bytes are
written unchanged.

- `build.sh`: decoder A (streaming bit accumulator) and TIFF reader A
  (struct-based IFD parse with full GeoTIFF and metadata checks). It writes
  `samples/<id>/<series>/<TILE>_agb_2020_11250x11250.u16le.bin`,
  `index/<id>/samples.jsonl` (with min, max, zero share, distinct count and
  SHA-256 per sample) and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: TIFF reader B (an independent `int.from_bytes` IFD parse) and
  decoder B (random-access 3-byte bit window, with the code width derived
  from the table size). It re-decodes every strip, byte-compares every row
  of every sample and recomputes the histogram row by row (struct unpack
  rather than build's memoryview cast). It then re-checks the policy, the
  index rows, the sample SHA-256 and the manifest `sample_count` and
  `total_size_bytes`.
- `scripts/selftest_agb.py` runs before both. It checks both decoders
  against an independent encoder with libtiff semantics: random,
  low-entropy, constant and KwKwK inputs, plus streams long enough to need
  several Clear codes. It also checks that truncated streams and wrong
  lengths are rejected, and that a synthetic 40 × 40 GeoTIFF parses with
  both readers and decodes back to its pixels. Both decoders also agreed
  byte for byte on 450 real strips (150 per tile) during authoring.

Runtime: pure Python at about 4–7 MB/s of decoded output, so roughly 1 min
per tile for build and a little more for verify.

## Scope and selection

- **Only epoch 2020, the AGB layer and three tiles.**
  - The `AGB_SD` files (per-pixel standard deviation) are a different
    quantity and are excluded.
  - Other epochs (2007–2022) are excluded: the same tile in another year is
    nearly identical (biomass changes slowly), so adding years would inflate
    the count with near-duplicates.
  - Each decoded tile is 253,125,000 bytes, so a fourth tile would exceed
    the 1 GB primary cap. The recipe collects whole tiles at their natural
    boundary and does not sub-tile them.
- Three samples is below the soft guideline of about 5. This is a
  consequence of the large natural record together with the cap. Each
  sample holds 126.6 M values.
- The tiles were chosen to be forest-dominated and on different continents:
  two tropical rainforest tiles with different biomass ranges (Amazon and
  Central Africa) and one subtropical/montane mosaic (southern China and
  mainland SE Asia).

## Novelty

- `novelty.py --url dap.ceda.ac.uk/neodc/esacci/biomass` finds no URL match.
  The term "biomass" matches only `usda_fia_ca_tree_measurements_f32`, which
  is tabular field-plot tree measurements, not a raster.
- No local or downstream recipe holds a biomass raster.
- The nearest 16-bit Earth-observation raster families are:
  - `isric_soilgrids_clay_i16` (soil clay content);
  - `mpc_modis_mod13a1_ndvi_i16` (vegetation index);
  - `skadi_srtm_hgt` (elevation);
  - `sentinel2_l2a_reflectance_cogs_u16` (reflectance).
- The ESA CCI host is used locally only by the soil-moisture float32 recipe,
  which covers a different ECV.
- Strict v2 byte similarity is left to the gate.

## Files

- `download.sh`: fetches the licence artefacts and the 3 tiles (resumable),
  checks size and MD5, then runs `agb.py check-downloads` (licence hashes,
  TIFF structure, a test decode of the first, middle and last strip, and the
  SHA-256 per tile recorded in `download_check.json`).
- `build.sh`, `verify.sh`: see Conversion.
- `scripts/tiles.tsv`: the pinned inventory (its SHA-256 is pinned in
  `scripts/agb.py`).
- `discover.sh`: documents how the inventory was resolved. It is not part
  of the pipeline.
