# Météo-France SIM2 daily soil wetness index int16 development

## Outcome

Accepted `meteofrance_sim2_daily_soil_wetness_index_milli_u16`. Its single primary series is `sim2_swi_milli_i16`: the daily ISBA soil wetness index (SWI) from the Météo-France SIM2 (SAFRAN-ISBA-MODCOU) hydrometeorological reanalysis over metropolitan France. Values are stored as exact signed int16 milli-SWI.

The dataset id keeps the `_u16` suffix it was given at proposal time. The full 1959–2022 files contain rare small negative SWI values, root-zone water below the wilting point, down to −0.079. The stored dtype is therefore signed int16, and the manifest and index declare `numeric_kind = "int"`; the README discloses this. A precedent exists: `ena_prjeb2221_illumina_gaii_srf_slxi_intensity_u16` was accepted with an `_i16` series.

This family is a new source within the soil-moisture modality. The existing families differ in generation process:
- `fao_wapor3_l1_dekadal_relative_soil_moisture_permille_i16`: global satellite rasters with an ocean fill
- `ukceh_cosmos_uk_tdt_soil_vwc_30min_i16`: in-situ 30-minute probes
- `esacci_sm_combined_daily_soil_moisture_f32`
- `dwd_cdc_derived_soil_daily_grass_topsoil_moisture_nfk_u8`

None of them is a multi-decade daily land-surface-model reanalysis field.

## Source and rights

- Source: data.gouv.fr dataset *Données changement climatique - SIM quotidienne* (id `6569b27598256cc583c917a7`), organization Météo-France.
- Files: `https://meteofrance.s3.sbg.io.cloud.ovh.net/data/REF_CC/SIM/QUOT_SIM2_<year>.csv.gz`, on an anonymous OVH S3 bucket.
- Pinned objects: 22 (1959, 1962, …, 2022), each pinned by size and S3 ETag (three use 17-part multipart ETags), LastModified 2026-07-31.
- Download: 3,045,997,056 bytes.
- License: Licence Ouverte / Open Licence 2.0 (Etalab). The data.gouv.fr API returns `"license": "lov2"` for the dataset whose resources are exactly these bucket objects. The license permits reuse, redistribution and commercial use with attribution.

## Shape and conversion

Each natural record is one published complete calendar-year file: all 9,892 SAFRAN 8 km cells × 365/366 days, cell-major then date. A sample is that file's SWI column (column 15 of the fixed 29-column header) in native row order, so a sample has 3,610,580 or 3,620,472 values.

SWI text has at most 3 decimals with trailing zeros trimmed. Integers are printed as `1.0` and `0.0`, which are the only tokens ending in zero. The build parses each token as an exact decimal (value × 1000, optional leading minus). Blank, `+`-signed, exponent-form, >3-decimal or implausible (outside −1000..5000) tokens abort the build.

The build also asserts:
- the exact header
- 29 fields per row
- contiguous cells, each with consecutive dates from 1 January to 31 December
- exactly 9,892 cells per year
- at least 80% of tokens carrying 3 decimals

The decimal split is 90.0/9.0/1.0% (3/2/1 digits) in every year, which is a uniform 0.001 lattice. Negative values are kept: there are 23 (1977) to 4,385 (2022) per year, at most 0.12% of a year's values.

Excluded:
- 1958, which starts on 1 August
- 2023–2026, which the provider republishes every two weeks
- the rolling `latest` file
- the other 28 columns

## Accepted output

- Primary samples: 22
- Primary values: 79,482,220
- Primary bytes: 158,964,440
- Sample sizes: 3,610,580 values (17 years) and 3,620,472 values (5 leap years); median 3,610,580
- Value range: −79..2128 milli-SWI; 1,677–1,937 distinct values per sample
- zlib −9: about 1.60–1.63x per sample
- Aggregate SHA-256 of the samples concatenated in year order: `0e5e42dfa5f21cc625839493cc0e079f5b657ec81925767a66ae7536a28161f2`
- Strict v2: STRONG. The nearest family is `tr_ood:voltage_clamp_im_i16` (fdist 0.4856, d_bf 0.448). best_bf is 2.93 (top op `zl.sparse_num`), gap_pct is −0.16, and mode share is 0.23%. There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py` passed with no warnings.
- I ran `verify.sh` myself (VERIFY OK, exit 0). It re-derives every sample value by value with an independent zlib + 29-field split + `decimal.Decimal` decoder. It also re-checks size and ETag of every download, sha256, the index, the cell set, negatives, degeneracy and duplicates.
- A live HEAD on 1959, 1965 (multipart) and 2022 matches the pinned size and ETag.
- `build.sh` reads only local `.data/downloads` files.
- Byte inspection with `struct '<h'` on 1959, 1977, 1992 and 2022:
  - distributions shift between years, and no cell is constant
  - day-to-day steps inside a cell are small (median 7–9, 2–3% zero), with larger jumps at cell boundaries
  - the 1992 cell 0 values equal the raw tokens (0.733 → 733)
  - same-position equality across years is 0.2–0.3%, so years are not near-duplicates
- Raw-token check: the tokens with a trailing zero are only integer values written as `1.0`; there is no precision change between years.
- License: I fetched the data.gouv.fr API myself (lov2, Météo-France, 70 QUOT_SIM2 resources on the pinned bucket). I grepped the scripts and found no credentials.
- novelty.py crashed on a malformed URL in another recipe, so I ran it through a /tmp wrapper that skips unparsable URLs:
  - URL and term matches point only to this staging recipe; the shared host belongs to the unrelated radiosonde recipe
  - `--type`, `--instrument` and `--archive` return 0 matches
  - the registry and ledger hold no earlier SIM2 attempt
- Cosmetic leftovers, not blocking: the header comment of `build.sh` still says "uint16", and the dataset id keeps `_u16`. Both are covered by the README dtype note.
