# mpc_modis_mod21a2_tes_emissivity_u8

Terra MODIS **MOD21A2 Collection 6.1** 8-day 1 km land-surface **spectral
emissivity** for thermal-infrared bands 29 (8.55 um), 31 (11.0 um) and 32
(12.0 um), as complete source-native uint8 sinusoidal tiles, from the
Microsoft Planetary Computer COG mirror (`modis-21A2-061`).

MOD21 retrieves LST and the three band emissivities simultaneously with the
ASTER-heritage **Temperature/Emissivity Separation (TES)** algorithm plus
Water Vapor Scaling. This makes it a different algorithm and quantity from the
split-window MOD11 product, and from every MODIS layer already in the corpus
(FPAR, NDVI, NDSI snow, fire mask).

## Scope

- Product: `MOD21A2.061` (Terra only; Aqua `MYD21A2` items share the STAC
  collection and are excluded by `platform=terra` plus the `MOD21A2.` ID prefix).
- Layers: `Emis_29`, `Emis_31`, `Emis_32` only. LST, QC, view angle/time and
  the HDF are never fetched.
- Composites: 2023 DOY 105 (2023-04-15..22) and DOY 281 (2023-10-08..15).
- Tiles: 46 land tiles. They are 13 in Africa (Sahara, Sahel, Red Sea, Namib,
  Kalahari, Zambia), 16 in Asia (Arabia, Iran, Karakum, Thar, Aral, Kazakh
  steppe, Dzungaria, Taklamakan/Tibet, Gobi, Qaidam, China, West Siberia),
  3 in Australia, 6 in North America, 4 in South America (Altiplano, Chaco,
  Monte, Cerrado), 1 in Europe and 3 on the East-Antarctic ice sheet.
- Output: 276 samples = 46 tiles x 2 composites x 3 bands, in **one series
  per band** (bands are never mixed):

| series | samples | bytes |
|---|---|---|
| `modis_mod21a2_8day_emis29_u8` | 92 | 132,480,000 |
| `modis_mod21a2_8day_emis31_u8` | 92 | 132,480,000 |
| `modis_mod21a2_8day_emis32_u8` | 92 | 132,480,000 |

Download: 276 COGs, 199,616,543 bytes. Primary output: 397,440,000 bytes.

## Values

Each sample is the raw 1200x1200 uint8 DN grid, row-major (y, x), unchanged:

    emissivity = 0.49 + 0.002 * DN      (DN 1..255 valid, DN 0 = fill)

Both the embedded GDAL/HDF-EOS metadata of every file (`add_offset 0.49`,
`scale_factor 0.002`, `_FillValue 0`, `valid_range 1, 255`) and the
Earthdata catalog variable table confirm the offset. The STAC `item_assets`
list only the scale. Fill (DN 0) marks ocean, cloud-contaminated or
unretrieved cells. It is kept in place and counted per sample in the index.
The fill mask is identical across the three bands for 90 of the 92 realized
tile-composites. The two exceptions are both h11v10 (Andes/Atacama): at DOY 105,
band 32 has 27 more fill cells than bands 29/31, and at DOY 281, band 31 has one
more fill cell. These are source values, kept as stored. The build reports this.

The probes measured these character traits:
- Band 29 sits on the quartz reststrahlen feature. Over the Sahara (h20v06),
  DN spans about 95-255 with about 150 distinct values, and about half the
  pixels fall below DN 150 (emissivity < 0.79).
- Bands 31 and 32 are narrow: typically DN 180-250, with 16-60 distinct
  values per overview.
- A very small fraction (< 0.1 %) of pixels sit at DN 255 (emissivity 1.0) or
  at implausibly low DN (down to 1) over the Antarctic ice sheet. These are
  TES edge cases of the product, kept as stored.

## Tile/date selection

`scripts/probe.py` ran one STAC search per composite (2023 DOY 017, 105, 185,
281; ~320 Terra items each, one page). For 71 candidate land tiles, it
range-read the first 16 KiB of each Emis COG. That header gave blob size,
Azure MD5, TIFF structure, scale/offset/fill, and the embedded QA
percentages (`scripts/probe_screen_20261130.tsv`). `QAPERCENTMISSINGDATA`
matches the decoded DN-0 fraction (h08v05: 22 % vs 21 %).
`scripts/select_plan.py` keeps every tile whose missing percentage is <= 30
in both DOY 105 and DOY 281. That pair passed the most tiles (46) of the six
pairs. The script then writes `sources.tsv` with exact item IDs (production
timestamps), sizes, MD5 and URLs.

## Scripts

- `download.sh` fetches the anonymous SAS signature (refreshed every 20 min
  and after any failure; stored mode 600, never printed). It downloads the
  276 pinned COGs with resumable curl (`-C -`, speed-limit stall detection,
  no max-time) and checks size, MD5 and TIFF magic. It then validates every
  header and the HDF-EOS metadata with `scripts/mod21a2_cog.py
  --check-headers` (Predictor must be 1) and writes SHA-256 receipts. A
  persistent 404 means LP DAAC reprocessed a granule (new production
  timestamp); re-pin with the two scripts above.
- `build.sh` (`scripts/build_samples.py`) decodes IFD0 with the strict
  reader. It inflates the 9 Deflate tiles with exact-length checks and crops
  the 512-px tile padding to 1200x1200. It writes one `.u8.bin` per
  (tile, composite, band), plus `index/<id>/samples.jsonl` and
  `filtered/<id>/ingest_stats.json`. Fatal conditions: fill > 50 %, < 8
  distinct valid DN, a constant grid, or a duplicate grid.
- `verify.sh` (`scripts/verify_samples.py`) does not import the build
  decoder. It re-decodes every source with its own minimal TIFF reader and
  requires byte identity. It recomputes all index statistics from the stored
  bytes with the same fill policy, and checks per-series counts and bytes
  against the manifest and plan. It also requires that the two composites of
  each tile and band differ in at least 1 % of pixels.

The decoders were tested on a synthetic 1200x1200 tiled TIFF with overviews.
Both are byte-exact, and both reject Predictor 2, wrong-band metadata and
truncation. They agree byte-for-byte on real h20v06 COGs, whose MD5s match
the Azure `x-ms-blob-content-md5`.

## License

CC0-1.0, per NASA Earthdata Data Use Guidance: "Unless the content is marked
with a use restriction or license, data provided from a NASA-led mission are
licensed as Creative Commons Zero (CC0)." The MOD21A2.061 catalog entry
(https://www.earthdata.nasa.gov/data/catalog/lpcloud-mod21a2-061, the
redirect target of the LP DAAC product page) says the dataset "is openly
shared, without restriction". Cite: Hulley, G., Hook, S. (2021),
MOD21A2.061, NASA LP DAAC, https://doi.org/10.5067/MODIS/MOD21A2.061.

## Caveats

- Bands 31/32 have low entropy (narrow emissivity range). They could come out
  close to other MODIS-grid uint8 families in the similarity gate. Band 29
  carries most of the diversity.
- Granules are flagged `REPROCESSINGPLANNED: further update is anticipated`,
  so the pinned production timestamps may eventually be superseded upstream.
