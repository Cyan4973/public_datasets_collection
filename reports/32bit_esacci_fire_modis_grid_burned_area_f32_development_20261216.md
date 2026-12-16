# ESA Fire_cci MODIS v5.1 grid burned-area float32 development

## Outcome

Accepted `esacci_fire_modis_grid_burned_area_f32`. It holds 120 complete monthly global `burned_area` grids from the ESA Fire Climate Change Initiative MODIS Fire_cci Burned Area Grid product v5.1 (FireCCI51, University of Alcalá; DOI 10.5285/3628cb2fdba443588155e15dee8e5352). The grids cover every month of the ten even years 2002-2020 and are kept as source-native float32 (m² per 0.25° cell).

This is a new quantity for the corpus. No burned-area family exists locally, in the registry, or downstream. The only fire material is `modis_active_fire_mask_u8`, which holds 8-bit MOD14A2 active-fire classes, a different quantity at a different width. Strict v2 rates the family STRONG: best_bf 136.98 (`zl.sparse_num`), gap_pct +25.88. The nearest family is `local:noaa_psl_cpc_conus_unified_daily_precip_f32` at fdist 1.318, d_bf 3.04 and c_top3 3.13, not a clone.

## Source and rights

- Source: CEDA archive `https://dap.ceda.ac.uk/neodc/esacci/fire/data/burned_area/MODIS/grid/v5.1/{YYYY}/{YYYYMM}01-ESACCI-L4_FIRE-BA-MODIS-fv5.1.nc`. These are classic CDF-1 netCDF files of 95,419,576, 95,419,592 or 95,419,596 bytes.
- Access: anonymous HTTPS range GETs. Each file contributes a 32 KiB head (SHA-256 pinned, Content-Range total equal to the pinned file size) plus exactly the `burned_area` byte range. The other ~91 MB per file (standard error, burnable and observed fractions, patch counts, 18 vegetation-class layers) are never fetched.
- Inventory: `scripts/inventory.tsv` gives, per month, the name, size, CEDA md5 (documentation only), head SHA-256, begin offset, vsize and burned_area-range SHA-256. Its own SHA-256 (`62d004e2…d5b5`) is pinned in `scripts/firecci.py`.
- Licence: ESA CCI Fire terms and conditions PDF (193,690 bytes, SHA-256 `8b68f6f7…b8d3`, re-fetched and checked on every download). It says: "The CCI datasets held on the CCI Open Data Portal may be used by any user for any purpose", with acknowledgement of ESA CCI and Fire CCI and citation of the dataset DOI. Every file's global attribute reads `license = "ESA CCI Data Policy: free and open access"`. The pinned 00README names the same PDF. Its "Please contact the CEDA helpdesk for access" line is CEDA template text, and the files are served anonymously. The accepted `esacci_sm_combined_daily_soil_moisture_f32` and `esacci_biomass_v6_agb_100m_tiles_u16` recipes use the same ESA CCI terms.

## Shape and conversion

- Natural record: one monthly global 0.25° grid file. One sample is that month's full `burned_area` field: 720 × 1440 = 1,036,800 values, row-major, latitudes north to south from 89.875 and longitudes east from -179.875.
- Variable: `burned_area`, NC_FLOAT big-endian, dims (time = 1, lat, lon), units `m2`, standard_name `burned_area`, cell_methods `time: sum`. It has no `_FillValue`, `missing_value`, `scale_factor`, `add_offset` or `valid_*` attribute, and any of them would be fatal.
- Conversion: parse the header, require begin to equal the pinned value (33976 for 2002-2016, 33992 for 2018, 33996 for 2020) and vsize to equal 4,147,200, then byte-swap the contiguous range to little-endian float32. Every cell is kept, zeros included, in source order.
- Missing-value policy: zeros are true 0 m² values and are kept. NaN, ±inf, negative values and values above 7.8e8 m² (the largest cell area) are fatal in download, build and verify. So is a month with fewer than 1,000 non-zero cells or ≤100 distinct non-zero values.
- Value lattice: non-zero values are `floor(n × 53,664.6 m²)` rounded to float32, where n = 1…14,200 is the number of burned MODIS 250 m pixels in the cell. This is the source's own NC_FLOAT storage; the recipe neither widens nor remaps anything.

## Accepted output

- Samples: 120 (all 12 months of 2002, 2004, …, 2020)
- Values per sample: 1,036,800 (4,147,200 bytes). The median equals this.
- Primary values: 124,416,000
- Primary bytes: 497,664,000
- Download: about 501.9 MB (120 × (32,768 + 4,147,200) bytes plus the licence files)
- Non-zero values: 1,643,217. Overall zero fraction 0.986793; per sample 0.976452-0.992283.
- Non-zero cells per sample: minimum 8,001 (2002-03), median 12,983, maximum 24,415 (2002-09)
- Smallest non-zero value: 53,664 m² in every sample
- Per-sample maxima: 316,943,520 to 762,038,272 m² (2014-01)
- Distinct sample SHA-256 values: 120 of 120

## Judge checks

- `python3 tools/autocollect/gate.py staging/esacci_fire_modis_grid_burned_area_f32` passed. Its only warning is that every float is integral, answered below.
- `bash staging/esacci_fire_modis_grid_burned_area_f32/verify.sh` passed: self-test ok, "verify ok: 120 samples, 497664000 bytes". build.sh reads only local `.data` files.
- Dry runs of `firecci.py plan-heads` and `plan-ranges` (plans written to /tmp) were empty: all 120 heads match their pinned SHA-256 and all 120 ranges are present. `burned_area_sha256.tsv` marks all 120 as pinned. The driver's download predates the range pins (its log says "0 sha256-pinned"), and the pins were copied from those validated bytes.
- Bytes, read with my own struct scripts over 30 samples:
  - No NaN, inf, negative or -0 values.
  - Non-zero values span 10^4.7 to 10^8.9.
  - Every distinct value matches `f32(floor(n × 53,664.6))` (8,092 of 8,094; the 2 misses come from my constant's precision).
  - Low-byte entropy is 6.95 bits over all 256 values, trailing-zero mantissa bits are roughly geometric, and 47% of non-zero values are ≥2^23. The width is therefore genuinely used, with no f16 or bf16-exact narrower form. This differs from `lambda_wmap_uncal_tod_radiometer_counts_f32`, whose values were u16 integers with a constant 0x00 low byte.
- Physical sanity:
  - About 87-92% of burned cells have a burned neighbour.
  - There are no burned cells in the mid-Pacific box.
  - January fires concentrate at 0-30N and September fires at 30S-0 and 30-60N.
  - 201008 and 201208 overlap in 12,738 burned cells but share only 31 values, so they are not near-duplicates.
- Homogeneity: the 2002-2016, 2018 and 2020 processing vintages differ only in id, dates, tracking_id, keywords_vocabulary and coverage-duration attributes. Source, product_version and burned_area attributes are identical.
- Rights: I extracted the terms PDF text with stdlib zlib and read the pinned 00README and in-file licence attributes. The CEDA catalogue page was unreachable from this session, so the "unrestricted access" category rests on the builder's probe and the evidence above.
- Novelty: `novelty.py --url` and `--terms` (fire_cci, firecci, burned area, burned_area, FireCCI51, burnt) matched only this recipe. `--type`, `--instrument` and `--archive` each returned 0. `--vocabulary` lists no burned-area type.
- Fill warning (mode_share 0.9963): justified.
  - The dominant value is a true 0 m² of a CF `time: sum` variable that declares no fill. It appears where nothing burned in the month (ocean, ice, desert, unburned land) and varies with season.
  - It cannot be repaired inside the recipe: cropping to fire regions would be preparation, and dropping zeros would be a selector-gap stream.
  - Precedent for intrinsically sparse material includes `uci_dorothea_binary_molecular_features_u8` (about 98.6% zeros) and `hf_intel_pruneofa_bert_sparse90_encoder_linear_weights_f32` (90%).
  - This acceptance is in effect the judge waiver that the `jrc_ghsl_built_s_e2020_100m_surface_u16` record names as its retry condition for intrinsically sparse whole-record rasters.
