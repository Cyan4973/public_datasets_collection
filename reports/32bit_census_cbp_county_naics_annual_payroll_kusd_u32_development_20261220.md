# County Business Patterns annual payroll uint32 development

## Outcome

Accepted `census_cbp_county_naics_annual_payroll_kusd_u32`. It takes the annual payroll (`ap`, thousands of US dollars) of every published county x NAICS row from all 26 NAICS-era US Census Bureau County Business Patterns county files, 1998-2023. Each reference-year county file is one native little-endian uint32 sample, in published row order.

This is the first CBP family in the corpus. The only local family of the same measurement type is `bls_qcew_county_quarterly_wages_i64`. It comes from a different agency (BLS QCEW, state UI tax records), measures a different quantity (quarterly wages in whole dollars) and is 64-bit. Downstream, the nearest material is `census_pums_wage_income_u32`, which is ACS person-level microdata and not establishment aggregates.

## Source and rights

- Source: `https://www2.census.gov/programs-surveys/cbp/datasets/<YYYY>/cbp<YY>co.zip`, 1998-2023.
- 26 zips, 387,401,664 bytes. Each holds a single deflated CSV of 105-187 MB.
- Census publishes no checksums. `scripts/resources.tsv` pins, per year, the zip size, member name, compressed and uncompressed member size, CRC32 and the exact header line. `download.sh` checks all of them and parses every row semantically. The manifest records each zip's sha256.
- License: CC0 1.0. The Census Bureau's own API catalog entries for CBP (`https://api.census.gov/data/2021/cbp.json`, `.../2023/cbp.json`) declare `license = https://creativecommons.org/publicdomain/zero/1.0/` and `rights = public`.
- CBP is also a work of the US Government (17 U.S.C. 105). Cite the U.S. Census Bureau.

## Shape and conversion

- **Natural record:** one reference-year county file. The sample is its `ap` column, in published order: state, county, then the NAICS hierarchy from the all-sector `------` total down to 6-digit industries. Statewide `fipscty=999` rows stay in place.
- **Conversion:** columns are located by case-insensitive header name (the 2015 headers are uppercase). Each value is `int(ap)` written as `<u4`. Nothing is sorted, deduplicated or scaled.
- **Withheld cells** are dropped:
  - 1998-2006: a non-empty `empflag` (A-M).
  - 2007-2023: `ap_nf` D, S or N.
  - `ap_nf` G, H and J (noise-infusion levels) are kept.
  - Every dropped row must carry `ap = 0`, and unknown flags stop the run. The full build passed, so no real payroll was discarded.
  - No unflagged zeros exist.
- **Realized drops:**
  - 1998-2006: 66-68% of rows.
  - 2007-2016: 55-61% (D; 14 S in 2015).
  - 2017: 12% (S).
  - 2018-2023: none. From 2017 Census stopped printing fully withheld rows.
- **Excluded:**
  - The SIC era (1986-1997), whose industry coding differs.
  - The `emp`, `qp1`, `est` and size-class columns, which measure other quantities.

## Accepted output

- Primary series: `ap_kusd_u32` (uint32, little-endian, native_numeric)
- Samples: 26, one per year 1998-2023
- Primary values: 22,732,785
- Primary bytes: 90,931,140
- Values per sample: minimum 703,338 (2005), median 841,278, maximum 1,100,961 (2023)
- Per-year maximum: 123,783,190 (1998) to 339,413,027 (2023, New York County NY all-sector total)
- Per-year median: 2,074-3,492
- Values above 65,535: 1,453,221 (6.39%), rising from 4.86% (1998) to 8.22% (2023)
- Distinct values per year: 70,319-115,197
- Aggregate decoded SHA-256 (samples concatenated in year order): `2b8af73f00751df4bd41982abd46968ec4a8b0927c44088f1a0c9c06ccc0dd34`
- Strict v2: STRONG. Best brute-force ratio 2.62 (top operation `zl.range_pack`), gap_pct -8.52. Nearest family is `wikimedia_caching2019_text_cdn_ttfb_us_u32` (fdist 0.459, d_bf 0.12, c_top3 0.14), not a clone. No redundant series, sibling clones, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** I ran it myself; exit 0. Its parser does not import `cbp.py`. It reads each member as one buffer, checks its own CRC32 and splits fields by hand, and all 26 samples are byte-identical to the build. Its per-year drop counts match the README table.
- **Pins:** all 26 manifest `sha256` and `size_bytes` values match the local zips; `sha256sum -c SHA256SUMS` is clean.
- **Local only:** `build.sh` and `verify.sh` contain no network calls.
- **Bytes:** I inspected seven years with `struct`.
  - Distributions are heavy-tailed integer payrolls with no zeros.
  - Byte 2 is nonzero in 4.9-8.2% of values and byte 3 in about 0.01%. That is in line with accepted u32 count families (SEC FTD 5.57%, ENCODE Hi-C 1.2%, GEO RNA-seq 0.08%), so this is not a hollow widened 16-bit code.
  - Spot checks of 2023, 2015 and 2002 match the raw CSV `ap` cells, with D/A-flagged rows skipped.
  - The 2023 maximum traces to New York County (36-061) `------`, emp 2,322,720.
  - About 36% adjacent-equal pairs are genuine NAICS-hierarchy repeats.
  - Consecutive years share only 0.01-0.02% of values at the same position, so they are not near-duplicates.
- **Rights:** I fetched the Census API catalog JSON for CBP 2021 and 2023 myself; both declare CC0 1.0 and `rights=public`. A credential grep found nothing (the only hit was `read -u 3`, a file-descriptor read). The data are aggregates protected upstream by withholding and noise, so there is no personal data.
- **Novelty:** `novelty.py --terms` found no CBP family in the registry or downstream. `--url` crashes on an unrelated malformed corpus URL, so I grepped manually: the CBP host and path appear in no manifest. `--type administrative_wage_totals` lists only QCEW i64. The downstream directories hold PUMS wage income and QCEW only.
- **Homogeneity:** one quantity, unit, program and row structure. The disclosure-regime changes in 2007 and 2017 change which cells are published, not the unit or lattice. The 2002 file's regional state ordering is kept as published.
- **Caveats, non-blocking:**
  - Years share county and industry structure, so samples are related but not duplicated.
  - About 94% of values fit in 16 bits. That is a property of the payroll distribution, not of widening.
