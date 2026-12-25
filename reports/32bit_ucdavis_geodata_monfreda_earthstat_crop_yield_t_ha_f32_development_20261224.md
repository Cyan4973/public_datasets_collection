# EarthStat / Monfreda 2008 per-crop yield float32 development

## Outcome

Accepted `ucdavis_geodata_monfreda_earthstat_crop_yield_t_ha_f32`. It holds the per-crop yield rasters (tonnes per hectare, 1997-2003 average) of the EarthStat "Harvested Area and Yield for 175 Crops" product (Monfreda, Ramankutty & Foley 2008, *Global Biogeochemical Cycles* 22, GB1022). Each sample is one crop's harvested cells on the 5-arc-minute global grid, written as the original float32 words.

This is the corpus's first census-derived gridded crop-yield family. The nearest modality relatives are:
- `dataverse_fao_glw4_2015_livestock_heads_f32`: a 5-arc-minute livestock head-count raster.
- `mpc_gnatsgo_nccpi3all_crop_productivity_f32`: a unitless soil index on CONUS map units.

Strict v2 measured the family as novel (verdict OK). The nearest family is a u32 OLCI flag word at fdist 0.358, which is not a clone.

## Source and rights

- **Source:** `Monfreda_YieldPerHectare.zip` on the UC Davis geodata mirror (`https://geodata.ucdavis.edu/geodata/crops/monfreda/`, last-modified 2022-11-01).
  - The mirror's `prep.R` shows the zip is only a `zip -jX` repack of the original EarthStat GeoTIFFs plus the METADATA pdf.
  - The TIFFs still carry the producer's `MATLAB 8.0, Mapping Toolbox 3.6` Software tag.
  - The original EarthStat S3 bucket now answers NoSuchBucket.
- **Download size:** 20,209,410 bytes.
- **SHA-256:** `195b750384050b2bdd8579f9e3f86ca0ed341f357ff786c9650fcc92ba54a3e8`.
- **Other pins:**
  - Central directory sha256 `9524145a…9549`: 173 entries, i.e. 172 crop TIFFs plus the pdf.
  - Per-member CRC-32 and offsets for the 80 selected crops (`crops.tsv`).
- **License:** CC BY 4.0. The EarthStat dataset page puts "License: Creative Commons Attribution 4.0 International" in the same block as the "Yield: tons per hectare" product, and links the CC BY 4.0 deed.
- **Citation:** Monfreda et al. 2008, doi:10.1029/2007GB002947, and EarthStat.

## Shape and conversion

- **Natural record:** one crop's `<crop>_YieldPerHectare.tif`.
  - 4320x2160 IEEE float32: BitsPerSample 32, SampleFormat 3, PackBits (32773), 432x224 tiles.
  - Row 0 is at 90N and column 0 at 180W. 0 means not harvested; there is no GDAL_NODATA tag and no NaN.
- **Conversion steps:**
  1. Raw-inflate the member and check its CRC-32.
  2. Check the TIFF geometry.
  3. PackBits-decode the 100 tiles.
  4. Untile, dropping the 80 padded rows of the last tile row.
  5. Keep cells with value > 0 and finite, in row-major order.
  6. Write the original 4-byte words as little-endian float32.

  No value is rescaled, rounded or reprojected.
- **Crop rule (content-blind):** keep `*_YieldPerHectare.tif` members whose compressed zip size is at least 100,000 bytes. This keeps 80 of 172 crops.
  - The 92 excluded minor crops are tiny, near-constant rasters; for example carrotfor has 7,264 cells and 2 distinct values.
  - download, build and verify each re-derive the list and require it to equal `crops.tsv`.
- **Stream character:** values are piecewise constant along administrative units.
  - National FAO figures often sit on a 0.01 t/ha lattice; subnational and gap-filled values are unrounded.
  - Mean run lengths range from 7 (maize) to 51 (greenbroadbean).
- **Source artifacts, kept as published:** 236,110 cells (0.62%) hold positive values of about 1e-22 to 1e-19. They look like yields scaled down in the source.
  - legumenes: 159,115 of 210,155 cells (76%)
  - rubber: 48,267 (17%)
  - buckwheat, walnut, coconut, sugarbeet, tea: 0.5-3.4% each

  This is disclosed in the README and manifest, and follows the precedent of keeping documented source artifacts (EMPIAR row 0, DWD QN=3 runs, GoldenCheetah device artefacts).

## Accepted output

| Measure | Value |
|---|---|
| Primary series | `yield_t_ha_f32`, native little-endian float32 (ieee754) |
| Samples | 80 (one per crop) |
| Primary values | 37,824,382 |
| Primary bytes | 151,297,528 |
| Smallest sample | 210,155 values (legumenes) |
| Median sample | 456,656.5 values |
| Largest sample | 899,686 values (vegetablenes) |
| Distinct values per crop | 58 (pimento) to 16,039 (maize) |
| Highest modal share | 0.356 (rubber) |
| Value range (non-artifact) | about 0.019 to 446 t/ha |
| Drops beyond the zero background | none (no NaN, inf, negative or -0.0 cells) |

**Strict v2:**
- best_bf 61.61, top operation `zl.delta_int`, gap_pct 4.16, mode_share 0.2955.
- Nearest family: `mpc_sentinel3_olci_lfr_lqsf_flag_word_u32`, at fdist 0.358, d_bf 0.028, c_top3 0.193, so not a clone.
- No redundant-series, sibling-clone, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I ran `verify.sh` myself. It passed in 28.7 s; the independent stdlib-zipfile reader with its own TIFF and PackBits code matched all 80 samples byte for byte. `build.sh` and the scripts contain no network calls, and no file holds credentials.
- **Bytes:** I decoded maize, wheat, legumenes, rubber, tomato, melonetc, greenbroadbean and alfalfa with stdlib `array('f')`.
  - Exponent histograms center on 125-133, consistent with t/ha yields.
  - Quantiles are plausible per crop: maize median 2.39, tomato up to 440, alfalfa 3-80.
  - The artifact cells sit at exponents 55-64, exactly as disclosed.
  - The index min/max equal the stored float32 values.
- **Near-duplicates:** across all 3,160 crop pairs, the highest Jaccard overlap of distinct non-artifact value sets is 0.013, so the crops are distinct records.
- **TIFF tags:** I read the IFD of two members myself and confirmed the geometry, the float format, the georeferencing, the MATLAB Software tag, and that there is no nodata tag. The build stats record zero drops beyond the zero background.
- **Rights:** I fetched the EarthStat page (license block quoted above) and the mirror's `prep.R` (repack only) myself.
- **Novelty:**
  - `novelty.py` term search matched only this candidate itself.
  - `--type`, `--instrument` and `--archive` all returned 0.
  - `--url` crashes on an unrelated corpus URL, so I grepped the manifests, registry and ledger by hand. The only other recipe on the same host is `worldclim_tavg_10m`, a different dataset.
