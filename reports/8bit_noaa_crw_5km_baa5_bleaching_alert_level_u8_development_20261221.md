# NOAA Coral Reef Watch BAA5 bleaching alert level uint8 development

## Outcome

Accepted `noaa_crw_5km_baa5_bleaching_alert_level_u8`. It collects NOAA Coral Reef Watch's operational eight-category Bleaching Alert Area from the v3.1 daily global 5 km product suite.

It is distinct from the accepted `noaa_crw_5km_degree_heating_week_i16` recipe:
- DHW is a continuous 16-bit accumulation in 0.01 degC-weeks, read from `daily/dhw/`.
- BAA5 is CRW's published ordinal alert classification, read from its own `daily/baa5/` files.
- Levels 0-2 depend on HotSpot, which is not collected anywhere, and levels 3-7 on HotSpot >= 1 plus DHW bins. BAA5 therefore cannot be reconstructed from the DHW recipe.
- The two recipes share no dates.

Novelty is a new quantity from a known source, not a new modality.

## Source and rights

- Source: NOAA NESDIS STAR CRW archive, `https://www.star.nesdis.noaa.gov/pub/socd/mecb/crw/data/5km/v3.1_op/nc/v1.0/daily/baa5/{YYYY}/ct5km_baa5_v3.1_{YYYYMMDD}.nc`.
- Download: 36 files, 27,491,134 bytes, plus 36 official `.md5` sidecars.
- Pinning: `scripts/files.tsv` pins size and MD5 per file. Its own SHA-256 `4ab6b55b…20c2` is pinned in `scripts/crw_baa5.py`, which also asserts the 20-day date grid.
- License, from the CRW citation page: "NOAA Coral Reef Watch (CRW) data posted on the internet are freely available to the public. All content on this website is considered to be in the public domain and may be distributed freely."
- License inside the files: every file's `license` global attribute says the data "are available for use without restriction", with credit to NOAA Coral Reef Watch. The scripts check its prefix.
- Producer: a US federal agency product (NOAA/NESDIS/STAR). Anonymous HTTPS, no personal data.

## Shape and conversion

- Natural record: one daily global BAA5 netCDF4 file. A sample is the full stored `bleaching_alert_area` grid: 3600 rows north to south × 7200 columns west to east, row 0 = 89.975 N, column 0 = 179.975 W.
- Decode: a pure-stdlib HDF5 reader. `h5lite.py` and `itslive_h5.py` are byte-identical to the DHW recipe's copies.
- The reader requires:
  - unsigned 1-byte datatype;
  - shape (1,3600,7200);
  - filter pipeline shuffle(1)+deflate;
  - HDF5 fill value 251;
  - all four 1×1800×3600 chunks.
- Codes 0-7 are written unchanged, and 251 (land, sea ice, missing) is kept in place. The fill set changes with sea ice, so no static mask exists.
- Metadata checks: title "(Eight Categories)", id, product_version 3.1, source CoralTemp v3.1, the level legend, valid range 0..7, _FillValue 251, scale_factor 1, license, and mask flags.
- Value checks: the 251 cells must equal the file's own `mask != 0` cells exactly.
- Fatal policy:
  - codes outside {0..7, 251};
  - fill fraction outside 0.40-0.60;
  - one code at 80% or more of a sample;
  - water No-Stress fraction above 0.95;
  - fewer than 4 levels or fewer than 100k stressed cells in a sample;
  - any level absent from the collection;
  - duplicate samples.
- Dates: a fixed 20-day calendar grid, 2024-01-01 to 2025-12-01. The 2024 start is forced by `.md5` sidecar availability.

## Accepted output

- Primary series: `crw_baa5_5km_daily_u8`, uint8
- Samples: 36, each 25,920,000 values / bytes
- Primary values: 933,120,000
- Primary bytes: 933,120,000
- Fill 251: 459,422,993 cells (49.24%; per sample 47.84-50.42%)
- Water level totals:

| Level | Cells | Share of water |
|---|---|---|
| 0 | 339,802,941 | 71.73% |
| 1 | 90,064,803 | 19.01% |
| 2 | 16,299,942 | 3.44% |
| 3 | 10,428,935 | 2.20% |
| 4 | 6,721,240 | 1.42% |
| 5 | 4,290,299 | 0.91% |
| 6 | 2,562,343 | 0.54% |
| 7 | 3,526,504 | 0.74% |

- Level 7 present in 36/36 samples. Per-sample water No-Stress fraction 0.504-0.898.
- Aggregate SHA-256 of the samples concatenated in date order: `c5c57d88988e6e5536224e720e592d1047ba8ceaef4cf09612d39f6b4c9472a6`
- Strict v2 (driver): OK. best_bf 71.31, top op `zl.delta_int`, gap_pct -2.19. Nearest is `dwd_cdc_grids_germany_daily_frost_depth_cm_u8` at fdist 0.305. No redundant series, sibling clones, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I ran it myself, exit 0. The self-test passed, then all 36 samples were re-decoded through the independent assembly route and byte-compared, with the mask and time cross-checks.
- **build.sh:** reads only local `.data/downloads`. No network code in any Python file, and no credentials.
- **Bytes, geography:** a downsampled ASCII map of 2024-03-01 shows north at the top and continents in place, so quadrant placement is correct. Rows 0 and 3599 and the Sahara box are entirely 251.
- **Bytes, known events:** the GBR box (-20..-14, 145..150E) is mostly Alert Levels 1-2 on 2024-03-01 (the 2024 mass bleaching) and all No Stress on 2024-07-19. The Caribbean (10..20N, 85..60W) is mostly Alert Levels 1-3, with 4-5 present, on 2024-09-17, and all No Stress on 2024-03-01.
- **Bytes, diversity:** consecutive samples differ in 9.5-35.9% of shared water cells, and there are no duplicate digests. zlib-9 is 68-99x with a mean run of 118 cells: highly compressible, but natural, in line with accepted MRMS precipflag u8.
- **Rights:** I opened the CRW citation page and confirmed the public-domain statement covers the data posted online.
- **Novelty:** `novelty.py` crashed on a malformed URL elsewhere in the corpus, so I ran it through a urlparse-tolerant wrapper in /tmp. The only overlap is the DHW i16 sibling, which uses a different file and different dates. Nothing downstream, and type/instrument/archive return 0 matches.
- **Known limits:** the 2024-2025 window holds two annual cycles but only one global-bleaching regime. Samples 20 days apart are correlated through DHW's 12-week window. At 933 MB the total sits near the cap, the same total as the DHW sibling.
