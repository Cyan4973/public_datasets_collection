# Beck et al. (2023) Köppen-Geiger 0.1° climate class uint8 development

## Outcome

Accepted `beck2023_koppen_geiger_cmip6_0p1deg_climate_class_u8`. The recipe holds all 18 Köppen-Geiger climate classification maps of the Beck et al. (2023) release at 0.1° resolution, as native uint8 class codes.

- 4 historical 30-year periods, built from observation-based climatologies: 1901-1930, 1931-1960, 1961-1990 and 1991-2020.
- 2041-2070 and 2071-2099, each under SSP1-1.9, 1-2.6, 2-4.5, 3-7.0, 4-3.4, 4-6.0 and 5-8.5, built from 42 TCR/ECS-constrained CMIP6 models.

This is the first climate-regime classification raster in the corpus. It is new content within the existing categorical geo-product raster modality (WorldCover, geomorphons, IMS snow/ice, S2 SCL, LANDFIRE).

## Source and rights

- Producer: Beck et al. (2023), Scientific Data 10:724, doi:10.1038/s41597-023-02549-6. The data are figshare 10.6084/m9.figshare.21789074 v1, also listed on GloH2O at https://www.gloh2o.org/koppen/.
- Byte source: the Hugging Face mirror `serenia-science/koppen-geiger-classification`, pinned at commit `7b32837c4a04de5411ff92b5e17e2982056ebf8a`.
  - URLs use `resolve/<commit>/`.
  - Each file's size and LFS SHA-256 are pinned in `sources.tsv`.
  - figshare's API and ndownloader return HTTP 403 from this network.
- Downloaded: 18 GeoTIFFs totalling 3,852,866 bytes, plus `legend.txt` (2,409 bytes, SHA-256 `9c17d5d4…0599`).
- License: CC BY 4.0, with attribution to Beck et al. (2023).
  - DataCite lists `rightsList` = `cc-by-4.0` for DOI versions .v1, .v2 and .v3 and for the concept DOI.
  - The GloH2O page says: "Freely use, adapt, and share these maps under CC BY 4.0 … for both commercial and non-commercial purposes."
  - The mirror's own `apache-2.0` card label is not relied on.

## Shape and conversion

Each natural record is one complete period or period-and-scenario map: a classic little-endian GeoTIFF, 3600x1800, uint8, single band, LZW, predictor 1, 256x256 tiles (15x8), GDAL_NODATA `0`, tiepoint (-180, 90), 0.1° pixels.

The pure-stdlib decoder:

- checks the layout and georeference;
- LZW-decodes every tile (MSB-first, Clear 256, EOI 257, early change);
- reassembles the tiles and crops the right and bottom padding;
- writes the codes unchanged, row-major from 90°N to 90°S and from 180°W to 180°E.

Codes 1-30 follow `legend.txt`, from Af to EF. Code 0 (ocean / no data) is kept in place, and the display ColorMap is not applied. The 1 km, 0.5° and 1° variants, the confidence maps and the raw climatology zips are excluded.

## Accepted output

- Samples: 18. Each holds 6,480,000 values (3600x1800).
- Primary values and bytes: 116,640,000
- Value range: 0..30. Every map has a zero share of 0.6588, because the land/ocean mask is static and Antarctica counts as land (EF).
- Land classes per map: 30 in 15 maps, 29 in 2071-2099 SSP2-4.5, and 27 in 2071-2099 SSP3-7.0 and SSP5-8.5. The union covers all 30 classes.
- Land-cell agreement with 1991-2020, sampled: 0.89-0.91 for the other historical periods, 0.82-0.91 for 2041-2070, and 0.70-0.92 for 2071-2099. No rasters are byte-identical.
- Aggregate decoded SHA-256 of the samples in index order: `1fcbefe8b293b6b0f8883b6d61d81f91e5a3c2f7cdb2d5b3f7c3fa897f02ef2b`
- Strict v2: OK. best_bf is 53.2 (top op `zl.delta_int`) and the gap is -0.2%. The nearest family is `tr_train:power_hvac` at fdist 0.259. There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself. It completes in 15.8 s and re-decodes all 18 maps with two decoders, both byte-equal to the samples. `build.sh` and `verify.sh` are local-only; grep finds no network calls.
- **Independent decoder:** I wrote my own TIFF and LZW decoder (big-integer bit reader, dict table). It reproduces 1901_1930, 1991_2020, 2041_2070_ssp434 and 2071_2099_ssp585 byte for byte.
- **Geography:**
  - An ASCII thumbnail of 1991-2020 shows correct continents and Köppen groups.
  - Change rates across tile seams equal the interior rates, so the tiles are placed correctly.
  - The dateline column pair differs in 0.9% of rows.
  - Class shares on land are plausible.
- **Fingerprint:** the TIFF ColorMap entries 1..30 equal the `legend.txt` RGB triplets exactly.
- **Provenance:** the mirror's commit history shows all 18 0.1° maps uploaded in a single commit (`f6cd161c`, 2025-09-25), before figshare v2 (2026-01-14). The pinned commit only adds `INFO.txt` and the raw climate zips, so the recipe does not mix release versions.
  - Correction: the mirror's `README.md` contains only `license: apache-2.0`. The links to figshare v1, GloH2O and the paper are in `koppen_classification_raw_data/INFO.txt`, not in the README as the recipe text says.
  - Byte identity with figshare remains unverifiable (403), and the recipe documents this.
- **Rights:** I fetched the DataCite records and the GloH2O page myself and confirmed CC BY 4.0. The scripts contain no credentials.
- **Novelty:**
  - Term search: only this candidate matches.
  - `novelty.py --url` crashes with "Invalid IPv6 URL" (a tool bug). Grepping datasets/, attempts/, pipeline/, reports/ and ../transformer shows the source is not in the corpus.
  - Measurement type and instrument line: 0 matches each.
- **Caveat on diversity:** the maps are natural near-duplicates with a static ocean mask. This limits within-family diversity, but it is intrinsic to the complete product population. Precedent accepts this shape (`esacci_permafrost_v5_nh_pfr_ensemble_fraction_u8` with 4 annual grids, `noaa_ims_snow_ice_cover_u8` with 12 daily grids).
