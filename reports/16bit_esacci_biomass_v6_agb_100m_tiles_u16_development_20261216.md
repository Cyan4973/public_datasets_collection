# ESA CCI Biomass v6.0 AGB 100 m uint16 development

## Outcome

Accepted `esacci_biomass_v6_agb_100m_tiles_u16`: three complete 10x10-degree tiles of the ESA Climate Change Initiative Biomass v6.0 MERGED above-ground biomass (AGB) map for epoch 2020 at 100 m, decoded from LZW GeoTIFF to native little-endian uint16 Mg/ha.

This is the first forest-biomass raster in the corpus. The only related material is `usda_fia_ca_tree_measurements_f32`, which holds tabular field-plot tree measurements. The only other ESA CCI recipe, `esacci_sm_combined_daily_soil_moisture_f32`, covers a different variable (soil moisture) at a different width.

## Source and rights

- Source: CEDA archive, `https://dap.ceda.ac.uk/neodc/esacci/biomass/data/agb/maps/v6.0/geotiff/2020/`, which holds 598 `.tif` files: 299 AGB and 299 AGB_SD.
- Catalogue: https://catalogue.ceda.ac.uk/uuid/95913ffb6467447ca72c4e9d8cf30501, DOI 10.5285/95913ffb6467447ca72c4e9d8cf30501 (Santoro & Cartus 2025).
- Pinned tiles (size and CEDA MD5):
  - N00W070: 182,672,411 B, `a0826dd7aa99091acfd90c9ce689769c`
  - N10E020: 166,231,409 B, `dffb764f8527283afc80b46538140a82`
  - N30E100: 141,453,667 B, `b27dd231648724d472e831e1296b905c`
  - Total: 490,357,487 bytes.
- License: ESA CCI Biomass terms and conditions v2 (PDF 110,335 B, SHA-256 `f13640321f7bb396a24228350e47b621ec790272d317bb3d463f0da64d4aceb5`): "may be used by any user for any purpose". The only obligation is to acknowledge ESA CCI and the Biomass CCI project and cite the DOI. There is no non-commercial or no-derivatives clause.
- The CEDA catalogue API record says "unrestricted access" and "open use permitted". Each GeoTIFF's metadata says "ESA CCI Data Policy: free and open access".
- Access is anonymous over HTTPS.

## Shape and conversion

- Natural record: one 10x10-degree GeoTIFF tile. The layout is a classic little-endian TIFF with a single IFD: 11250x11250 uint16, LZW, Predictor 1, 11,250 one-row strips, EPSG:4326 at 1/1125 degree, no nodata tag, no scale or offset.
- Each strip is LZW-decoded to exactly 22,500 bytes. The decoded bytes are concatenated unchanged, north to south, into one raw uint16 sample per tile.
- Every pixel is kept. 0 is a real value (no woody biomass: non-forest, water or bare land).
- Build and verify both fail on any of the following: a value of 10,000 or more (an undeclared sentinel), a constant tile, a zero share above 60%, fewer than 200 distinct values, or a structural or geo-reference mismatch.
- Excluded:
  - the AGB_SD files (a different quantity);
  - other epochs (near-duplicates of the same tiles);
  - the coarser NetCDF products;
  - the remaining tiles: a fourth 253 MB tile would exceed the 1 GB cap, and the recipe does not sub-tile.

## Accepted output

- Primary samples: 3, of 126,562,500 values (253,125,000 bytes) each.
- Primary values: 379,687,500.
- Primary bytes: 759,375,000.

| tile | zero share | max | distinct | mean of non-zero |
|---|---|---|---|---|
| N00W070 | 4.43% | 602 | 588 | 260.5 |
| N10E020 | 7.47% | 710 | 706 | 173.8 |
| N30E100 | 22.82% | 431 | 432 | 77.7 |

- Aggregate SHA-256 of the three samples concatenated in index order: `843ecaf89d15dd16ce3e913136c07726237d1d3ab7dc0d3917cf922d8afe7186`.
- Strict v2: OK. best_bf 2.12, top op `zl.sparse_num`, gap -1.61%, nearest fdist 0.237 (`covertype_uci:cov_col_02`). No redundant, sibling, fill or interleave flags.

## Judge checks

- `gate.py staging/esacci_biomass_v6_agb_100m_tiles_u16`: PASS, no warnings.
- Re-ran `verify.sh`: exit 0 in 3:04. Selftest PASS. The independent TIFF reader B and LZW decoder B re-decoded and byte-compared every row of all 3 tiles. The histograms, index rows, SHA-256 and manifest totals matched.
- Third decoder: wrote my own bit-string TIFF-LZW decoder. It decoded 24 strips (first row, last row and 6 random rows per tile), and all 24 matched the samples byte for byte.
- TIFF header: dumped with `struct`. It confirmed a single IFD, uint16, LZW, Predictor 1, no GDAL_NODATA, and product metadata for AGB v6.0, 2020.
- Value distributions over 150 rows per tile: medians of 261, 105 and 39 Mg/ha, smooth histograms, no sentinel spikes, no all-zero rows, high pixel-to-pixel SAR noise. Rows are geographically plausible: the Sahel and Tibetan-plateau edges are near zero, while the Congo and Laos/Vietnam rows are high.
- Rights: extracted the terms PDF text from its zlib content streams; queried the CEDA catalogue API (unrestricted access, open use permitted); a one-byte range GET returned HTTP 206 anonymously. No credentials appear in any script, and build and verify make no network calls.
- Novelty: `novelty.py --url`, `--terms`, `--type/--instrument/--archive` (0/0/0) and `--vocabulary` found no biomass raster locally or downstream.
- Sample count: 3 is below the soft ~5 guideline. This is forced by the 253 MB natural record and the 1 GB cap. Accepted large-raster recipes with 1, 2 and 4 samples (`skadi_srtm_hgt`, `sentinel2_l2a_scene_classification_u8`, `nasa_pds_mola_megdr_i16`) are precedent, and the three tiles span distinct biomass regimes.
- Note: `download.sh` pins the licence PDF SHA-256, and CEDA last modified the PDF on 2026-12-07. A future PDF change will stop downloads until the licence is re-reviewed. This is intended behaviour, not a defect.
