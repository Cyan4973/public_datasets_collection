# swisstopo Swiss Map Raster 25 palette-index uint8 development

## Outcome

Accepted `swisstopo_smr25_national_map_palette_index_u8`. It holds the stored 8-bit colour-table indices of the official Swiss National Map 1:25,000 (Swiss Map Raster 25, colour combination 'komb'), with one complete latest-edition map sheet per sample.

This is the first topographic or cartographic map raster in the corpus, at any width. Its nearest relatives are other categorical 8-bit rasters: the Freedoom palette-index textures, the ESA WorldCover land-cover tiles, the CellMap organelle label volumes and the GOES flood-detection palette codes. The values are swisstopo's cartographic colour/layer codes (white background, forest fill, contours, hydrography, and several separate near-black layers for linework, lettering, rock drawing and the 1 km grid). They are category codes, not magnitudes, and are accepted under the same precedent as land-cover and segmentation-label rasters. Novelty kind: `new_quantity`.

## Source and rights

- Source: swisstopo STAC 0.9 collection `ch.swisstopo.pixelkarte-farbe-pk25.noscale` ("National Map 1:25'000"). It has 703 items covering 260 sheets, with editions from 1984 to 2024.
- Assets: `<item>/<item>_komb_1.25_2056.tif` for items `swiss-map-raster25_{2024_1089, 2022_1135, 2023_1185, 2022_1216, 2023_1251, 2023_1290}`.
- Download bytes: 101,201,854 (13.5–18.8 MB per sheet). Each file is pinned by size and by the SHA-256 published as STAC `checksum:multihash`, for example 1089 = `5a9cb9a3…57f8`.
- Shared IFD0 ColorMap SHA-256: `5c5296c57e01bea06524d6a6b89c052cbb10afb23a711dc8eba658d76887de30`.
- Licence: swisstopo OGD terms. The collection's own `rel=license` link points to https://www.swisstopo.admin.ch/ogd-conditions, and STAC names swisstopo as licensor. The terms say the data "may be used, distributed and made accessible. Furthermore, they may be enriched and processed and also used commercially. A reference to the source is mandatory." The geocat ISO record for the LK25 (`2987a492-a097-46f3-b162-abc1b3115f85`) says "Opendata BY: Open use. Must provide the source." Credit: ©swisstopo.

## Shape and conversion

- **Natural record.** One published LK25 sheet: the full-resolution image (IFD0) of the komb cloud-optimized GeoTIFF, 14000 × 9600 pixels at 1.25 m (17.5 × 12 km).
- **Sample layout.** One sample per sheet, row-major from the north-west corner. Sheets are not tiled or split.
- **Selection.** `scripts/discover.py` derives it deterministically:
  - Start from the regular sheets 1000–1999, latest edition each, with a 1.25 m komb asset: 253 sheets.
  - Keep the interior sheets, those with all 8 grid neighbours: 166 sheets.
  - Take positions `floor(step·j + step/2)` with step = 166/6.
  - A sampled mode-share guard of 0.75 applies; no replacement was needed.
- **Decoding.** Pure stdlib Python, `scripts/smr_tiff.py`:
  - It accepts classic little-endian TIFF only.
  - It checks the IFD0 profile: NewSubfileType 0, 8 bits, 1 sample per pixel, LZW, Photometric palette, Predictor 1, SampleFormat 1, 768-entry ColorMap, 512×512 tiles in a 28×19 grid (532 tiles).
  - It decodes TIFF 6.0 LZW tile by tile, and each tile must yield exactly 262,144 bytes.
  - Tiles are assembled row-major and the zero padding is cropped (336 columns on the right, 128 rows at the bottom).
- **Not applied or not used.** The colour map is not applied. The overview IFDs, GeoTIFF georeferencing tags, the kgrs variant (renumbered palette), the krel variant (RGB), the 2.5 m assets, older editions and the other scales are not used.
- **Missing values.** None. There is no NoData tag. Sparse tiles, wrong tile sizes, profile deviations and colour-table changes are fatal.

## Accepted output

| Sheet | Edition | Distinct | Mode (index 1) share |
|---:|---:|---:|---:|
| 1089 | 2024 | 30 | 0.432822 |
| 1135 | 2022 | 30 | 0.565837 |
| 1185 | 2023 | 31 | 0.648725 |
| 1216 | 2022 | 29 | 0.543703 |
| 1251 | 2023 | 32 | 0.725187 |
| 1290 | 2023 | 25 | 0.630632 |

- Primary series: `palette_index_u8` (uint8, little-endian, rank 2, axes y,x)
- Primary samples: 6
- Primary values: 806,400,000
- Primary bytes: 806,400,000
- Sample size: 134,400,000 values each (minimum = median = maximum)
- Value range: 1–37 on every sheet
- Strict v2: STRONG. best_bf 14.90, top op `zl.delta_int`, gap_pct −11.64. Nearest family is `janelia_cellmap_fibsem_organelle_groundtruth_labels_u8` at fdist 0.260 (d_bf 0.57, c_top3 0.87, not a clone).
- No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate.** `python3 tools/autocollect/gate.py staging/swisstopo_smr25_national_map_palette_index_u8` returned PASS with no warnings.
- **verify.sh.** I ran `bash verify.sh` myself: PASS in 39 s.
  - The separately written decoder in `verify_smr.py` (own IFD reader, accumulator-bit LZW, dict table, no import of `smr_tiff.py`) matched all 6 samples byte for byte.
  - The index min/max/distinct/mode share, sample SHA-256 values, manifest count and total, and shared colour map all held.
- **build.sh.** It reads only `.data/downloads`. `discover.py`, the only network-using Python, is documentation and is not called by the scripts.
- **Bytes** (stdlib inspection of all 6 samples, run from `/tmp/autocollect/<id>/`):
  - No zero values remain, so the padding was cropped.
  - Neighbouring-pixel equality across the 27 vertical and 18 horizontal tile edges (0.87–0.94) matches the equality inside tiles, so tiles are assembled correctly.
  - Mean horizontal run length is 10–19 pixels, natural cartographic structure.
  - The colour map is consistent with the documented meanings: 1 white, 3 (205,230,190) forest green, 11 (215,151,60) brown, 22 (210,238,255) light blue, 30–37 near-black layers.
  - Index 31 is a constant 0.48% on every sheet and fills the last column and row: it is the 1 km coordinate grid, a real map element, not an artifact.
  - All six SHA-256 values are distinct and the sheets cover non-overlapping areas.
- **IFD0 tags.** I dumped them myself: 14000×9600, LZW, palette, Predictor 1, 512×512 tiles, 532 tile offsets. It is followed by 5 overview IFDs of subfile type 1, none of which are decoded.
- **Rights.** I fetched the STAC collection JSON (`rel=license` → swisstopo OGD conditions, swisstopo as licensor), the terms page (use, redistribution and commercial use allowed with attribution) and the geocat record ("Opendata BY: Open use. Must provide the source."). There are no credentials in any script.
- **Novelty.**
  - `novelty.py --terms` shows no pixelkarte, smr25 or national-map match locally, in the registry, the ledger or downstream.
  - `--type/--instrument/--archive` returned 0/0/0.
  - `novelty.py --url` crashes on a malformed URL elsewhere in the corpus, so I grepped manifests, the registry, the ledger and the audit by hand: no pixelkarte or swiss-map-raster match.
  - The vocabulary has categorical and palette rasters but no map rasters, so this is labelled `new_quantity` rather than the scout's `new_modality`.
- **Volume.** Six samples is the most the 1 GB cap allows without tiling, which this repository forbids. Accepted recipes with the same shape include `gwosc_o3b_h1_bulk_strain_f64` (7×134 MB), `nasa_pds_mola_megdr_i16` (4×133 MB) and `sentinel2_l2a_reflectance_cogs_u16` (6 samples).
