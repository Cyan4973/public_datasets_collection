# OSI SAF OSI-403 Northern-Hemisphere daily sea ice type int8: development report

## Outcome

Accepted `osisaf_osi403_nh_daily_sea_ice_type_class_i8`. The recipe collects the EUMETSAT OSI SAF Global Sea Ice Type analysis (OSI-403, now OSI-403-d), produced by met.no and DMI. Each Northern-Hemisphere 10 km cell is classified daily as open water, first-year ice, multi-year ice or ambiguous, using a Bayesian classifier on passive-microwave features (SSMIS/AMSR2, AMSR3 from 2026-09) and ASCAT backscatter.

The local corpus has no sea-ice-type family, and neither does the downstream corpus. Related local families measure different quantities:
- `osisaf_cdr_v3p1_nh_sea_ice_conc_centipercent_i16`: same provider, concentration;
- `nsidc_g02172_nic_weekly_ice_chart_total_concentration_u8`: analyst chart concentration codes;
- `noaa_ims_snow_ice_cover_u8`: analyst surface category.

Novelty is labelled `new_quantity`. Categorical 8-bit geo rasters are already a known modality.

## Source and rights

- **Source.** met.no THREDDS `osisaf/met.no/ice/type/YYYY/MM/ice_type_nh_polstere-100_multi_YYYYMMDD1200.nc`, anonymous HTTPS OPeNDAP.
- **File list.** 522 pinned files in `file_list.tsv` (sha256 `1e94d678e52cc8909b80a4f9d3b4f46bf21138a467e0f51fa932d1449cf01d85`), resolved from the 261 monthly catalogs of 2005-03..2026-11. Each month contributes its 1st and 15th; no fallback day was needed.
- **License: CC BY 4.0.**
  - The OSI-403-d product page states "Licensed under CC BY 4.0 by EUMETSAT" and "Licence: CC BY 4.0". It gives DOI 10.15770/EUM_SAF_OSI_NRT_2006 and full-series coverage "2005-onwards", and lists OSI-403, OSI-403-b and OSI-403-c as earlier versions of the same product.
  - The site footer says products "are made available without charge under a CC-BY-4.0 licence".
  - The THREDDS rights text grants use "to every interested user, free of charge" with the "copyright (year) EUMETSAT" credit.
  - OSI-403-d files carry a `license` attribute, which the scripts require. Older files carry `distribution_statement "Free"` and `copyright_statement "Copyright 2012 EUMETSAT"`.
- **Attribution.** Cite EUMETSAT OSI SAF with the DOI.

## Shape and conversion

- **Natural record.** One daily NH analysis file. Its complete `ice_type` variable is a 1120 × 760 grid (851,200 cells), stored row-major (yc, xc), north row first.
- **Fetch.** Per file, `download.sh` fetches:
  - the DAS text;
  - the DAP2 subset `.dods?ice_type.ice_type`. Every response is exactly 851,392 bytes: the DDS, then `Data:`, then the XDR count 851,200 twice, then 851,200 raw bytes.
- **Conversion.** The bytes are written unchanged as int8. The DAP Byte carries `_Unsigned="false"`, so it is the netCDF signed byte, and 0xFF is the native `_FillValue` -1.
- **Coding.** Codes 1–4 have the same `flag_meanings` in every version.
- **Exclusions.** The Southern Hemisphere and all other variables (confidence, status flag, uncertainty, coordinates) are not fetched.
- **Product versions.**

  | product_id | version | files |
  |---|---|---|
  | OSI-403 | 3.1 | 253 |
  | OSI-403 | 4.0 | 121 |
  | OSI-403 | 5.1 | 17 |
  | OSI-403-d | 5.0 | 99 |
  | OSI-403-d | 5.1 | 26 |
  | OSI-403-d | 6.0 | 6 |

  Each pair is pinned per file and checked against the DAS. From v4.0 on, melt-season ice is coded 4 (ambiguous).

## Accepted output

- Primary series: `ice_type_nh_i8`, int8, little-endian, rank 2 (1120 × 760)
- Samples: 522; values and bytes: 444,326,400; median and every sample: 851,200 values
- Validated download: 447,785,316 bytes (3,358,692 DAS + 444,426,624 DAP)
- Value shares:

  | code | meaning | share |
  |---|---|---|
  | -1 | fill (land / outside the analysis) | 53.9 % |
  | 1 | open water | 36.5 % |
  | 2 | first-year ice | 5.5 % |
  | 3 | multi-year ice | 1.7 % |
  | 4 | ambiguous | 2.4 % |

- Grids containing multi-year ice: 379 of 522
- Strict v2 (driver):
  - verdict OK, best_bf 61.26, gap_pct +0.14, mode_share 0.616;
  - nearest family `noaa_gfs_pgrb2_0p25_haines_index_u8`: fdist 0.188, d_bf 1.02, c_top3 1.02, not a clone;
  - no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

1. **Gate.** `gate.py` passes with no warnings: 522 samples, 444,326,400 primary bytes, median 851,200.
2. **Verify.** I ran `verify.sh` myself and it passed in 17 s. That covers the selftest, an independent end-sliced and regex-DDS re-parse of all 522 responses with byte comparison, and the download-time SHA-256 records.
3. **Locality.** `build.sh` reads only local `.data/downloads`. The scripts have no network or credential references outside `download.sh`'s anonymous curl calls. The `file_list.tsv` hash matches its pin.
4. **Independent DAP parse.** My own stdlib parse of the 20050301, 20180801 and 20261115 responses gave the DDS `Byte ice_type[1][1120][760]`, counts 851,200/851,200, and a body byte-identical to the sample.
5. **Value domain.** I read 13 samples across all versions with `struct` int8. The values are only {-1, 1, 2, 3, 4}. Summer grids from v4.0 on are {-1, 1, 4}, as documented. zlib ratios range 47–58 in every version era.
6. **Spatial structure.** Downsampled ASCII maps show real Arctic geography:
   - Greenland and the Canadian Archipelago as fill;
   - multi-year ice north of Greenland and in the Archipelago;
   - first-year ice on the marginal seas;
   - the summer pack coded ambiguous.
7. **Near-duplicates.** Consecutive grids differ in 4,547–113,718 cells (median 20,254). Fill is constant in 431k cells, never present in 335k cells, and varies in 85k cells, which reflects the early v3.1 domain and the land mask.
8. **Rights.** I fetched the OSI-403-d product page (CC BY 4.0, full 2005-onwards series) and the THREDDS `catalog.xml` rights text myself, and read the DAS license and copyright attributes of a 2005 file and a 2026 file.
9. **Novelty.**
   - I ran `novelty.py` through a /tmp wrapper, because the stock script crashes on a malformed URL in another recipe.
   - The host is shared only with metno radar and the OSI SAF concentration CDR.
   - The `ice_type` hits in R2R recipes are substring false positives.
   - The type, instrument and archive queries return 0.
10. **Homogeneity.** I judged the version evolution (summer coding rule, fill domain) to be one operational product. The grid, codes, fill and compression regime are the same throughout.
