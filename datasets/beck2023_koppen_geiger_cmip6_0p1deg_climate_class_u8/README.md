# Beck et al. (2023) Köppen-Geiger maps, 0.1°, native uint8 class codes

This recipe collects native uint8 Köppen-Geiger climate class codes on the
global 0.1-degree grid (3600 x 1800). The maps come from Beck et al. (2023),
*High-resolution (1 km) Köppen-Geiger maps for 1901–2099 based on constrained
CMIP6 projections*, Scientific Data 10:724. Each sample is one complete map:

- 4 historical 30-year periods, from observation-based climatologies:
  1901-1930, 1931-1960, 1961-1990, 1991-2020.
- 14 future maps, from 42 TCR/ECS-constrained CMIP6 models:
  2041-2070 and 2071-2099, each under SSP1-1.9, 1-2.6, 2-4.5, 3-7.0, 4-3.4,
  4-6.0 and 5-8.5.

The recipe decodes the producer's LZW-tiled GeoTIFFs and writes the codes
unchanged.

- Codes 1-30 follow `legend.txt`:
  - 1-3: tropical (Af, Am, Aw)
  - 4-7: arid (BWh, BWk, BSh, BSk)
  - 8-16: temperate (Csa .. Cfc)
  - 17-28: cold (Dsa .. Dfd)
  - 29-30: polar (ET, EF)
- Code 0 means ocean / no data (`GDAL_NODATA 0`). It is kept in place.
- Rows run from 90°N to 90°S and columns from 180°W to 180°E.
- 18 samples x 6,480,000 bytes = 116,640,000 bytes.

## Source and license

- Producer record: figshare `10.6084/m9.figshare.21789074.v1`. The GloH2O
  page is https://www.gloh2o.org/koppen/.
- License: **CC BY 4.0**. Attribution to Beck et al. (2023) is required.
  - The DataCite record of the v1 DOI has `rightsList` =
    `cc-by-4.0` (Creative Commons Attribution 4.0 International).
  - The GloH2O page says: "Freely use, adapt, and share these maps under CC
    BY 4.0, with attribution to Beck et al. (2023) … for both commercial and
    non-commercial purposes."
- Access path: figshare (API and ndownloader) returns HTTP 403 from this
  network. The bytes therefore come from the Hugging Face mirror
  `serenia-science/koppen-geiger-classification`, pinned at commit
  `7b32837c4a04de5411ff92b5e17e2982056ebf8a`. URLs use `resolve/<commit>/`,
  never `main`.
  - The mirror README links the figshare v1 article, the GloH2O page and the
    paper.
  - The mirror keeps the figshare archive layout, and its `legend.txt` carries
    the Beck et al. citation.
  - The mirror card says `license: apache-2.0`. That is the mirror's label,
    not the producer's grant, and the recipe does not rely on it.
  - **Byte identity with figshare could not be checked**, because figshare
    returns 403. Instead, each file is pinned by its HF LFS SHA-256 and size
    (`sources.tsv`), and every map is checked semantically.
- GloH2O now advertises a newer archive. This recipe pins the 2023 v1 release
  as mirrored.

Citation: Beck, H.E., T.R. McVicar, N. Vergopolan, A. Berg, N.J. Lutsko,
A. Dufour, Z. Zeng, X. Jiang, A.I.J.M. van Dijk, D.G. Miralles (2023),
Scientific Data 10, 724, https://doi.org/10.1038/s41597-023-02549-6.

## Scope and homogeneity

All 18 maps share:

- one classifier (the Köppen-Geiger thresholds of Beck et al. 2023)
- one legend (30 classes)
- one grid (0.1°, EPSG:4326)
- one nodata convention
- one release

The only difference between maps is the input climatology: observation-based
for the historical periods, constrained CMIP6 for the future periods. If
strict process identity is required, the fallback is the 14 SSP maps only.

The release also offers 1 km, 0.5° and 1.0° variants. They are different
spatial regimes and are excluded, as are the raw climate-data zips and any
other product.

Properties to be aware of:

- **The land/ocean mask is identical in every map.** In the full build, the
  0 share is 0.6588 in each of the 18 maps (Antarctica counts as land, class
  EF). That is well under the 0.80 warning level.
- **Land classes per map:** 30 in 15 maps, 29 in 2071-2099 SSP2-4.5, and 27
  in 2071-2099 SSP3-7.0 and SSP5-8.5. All 30 classes appear across the maps.
- **The maps are near-duplicates at the cell level.** This is natural for the
  population: the same climate zones shift gradually across periods and
  scenarios.
  - Land-cell agreement with 1991-2020 (full build, sampled): 0.89-0.91 for
    the other historical periods, 0.82-0.91 for 2041-2070, and 0.70-0.92 for
    2071-2099. SSP5-8.5 2071-2099 has the lowest value.
  - SSP pairs within one period agree more closely (every 7th cell sampled,
    land only). In 2041-2070, SSP1-2.6 vs SSP1-1.9 is 0.974 and vs SSP5-8.5 is
    0.913. In 2071-2099, SSP1-2.6 vs SSP1-1.9 is 0.960 and vs SSP5-8.5 is
    0.771. SSP2-4.5 for 2041-2070 vs 2071-2099 is 0.946.
  - No two rasters are byte-identical; verify checks this.
  - `build_stats.json` records the agreement for all 18 maps.
- The class codes are ordered by the Köppen hierarchy, not by a physical
  magnitude.

## Scripts

- `download.sh` fetches the 18 maps (3,852,866 bytes) and `legend.txt`
  (2,409 bytes) with curl, using `-C -` resumes and stall-based limits.
  - A file must match its pinned size and SHA-256.
  - It must also pass `scripts/koppen.py check`: the layout and georeference
    checks, a full LZW decode, values in 0..30, the 0-share bounds, at least
    20 land classes, and geographic spot checks.
  - A file that fails is discarded.
- `build.sh` runs the decoder self-test, then decodes every map into
  `samples/<id>/koppen_geiger_class_u8/<sample_name>.bin`.
  - Sample names are `<period>` for historical maps and `<period>_<ssp>` for
    future maps.
  - It writes `index/<id>/samples.jsonl`, with shape, period, scenario,
    source and sample SHA-256, min/max and 0 share.
  - It writes `filtered/<id>/build_stats.json`, with per-map histograms and
    agreement.
- `verify.sh` re-decodes every map twice and requires byte equality with the
  samples:
  - once with the table decoder
  - once with an independent bit-serial prefix/suffix LZW decoder, over all
    120 tiles
  - It also re-checks the index fields, the value range, the 0-share bounds
    `[0.55, 0.85)` (warning at >= 0.80), at least 20 land classes per map,
    all 30 classes present across maps, the spot checks, the absence of
    duplicate or constant rasters, and the manifest totals.

Geographic spot checks, run on every map:

- the central Pacific and the southern Indian Ocean are 0
- the central Amazon is 1-3
- the central Sahara is 4 (BWh)
- the Greenland and East Antarctic ice sheets are 30 (EF)

These checks pin both the grid orientation and the legend.

Decoder notes:

- TIFF LZW uses MSB-first 9-12 bit codes, Clear 256, EOI 257, early change.
- The tiles are 256 x 256 (15 x 8). The right and bottom edge tiles are
  padded, and the padding is cropped.
- The self-test covers synthetic streams (KwKwK, 12-bit growth, table-full
  and explicit clears, truncation) and a synthetic tiled TIFF with edge
  padding, through both decoders.
- On real files, both decoders agree byte for byte.

## Breadth check (early, 4-map probe)

`zlsim.py gate` (Strict v2) ran on 4 decoded maps (1901-1930, 1991-2020,
2041-2070 SSP2-4.5, 2071-2099 SSP5-8.5).

- Verdict: **OK**, with no clones.
- Nearest family: `tr_train:power_hvac` at fdist 0.26.
- The nearest categorical rasters are further away: Cloudnet target
  classification at fdist 0.46, ChromHMM states at 0.52.
- best_bf is 51.4, and the production gap is -0.21%.

Re-run on the full 18-map build (2026-12-21): verdict **OK**, with no
redundant series, sibling clones, fill warnings or interleave warnings.
best_bf is 53.2 (top op `zl.delta_int`), the production gap is -0.2%, and
the mode share is 0.598. The nearest family is still `tr_train:power_hvac` at
fdist 0.259, above the 0.15 threshold. None of the 8-bit categorical raster
families (snow/ice, WorldCover, geomorphons, S2 SCL, GEBCO TID, LANDFIRE)
appear among the 10 reported nearest neighbours. Those are household power
series, Cloudnet target classification (0.46), ChromHMM states (0.52) and
mHealth activity IDs (0.52).
