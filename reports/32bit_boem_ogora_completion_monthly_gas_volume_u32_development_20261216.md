# BOEM OGOR-A completion monthly gas and oil volume uint32 development

## Outcome

Accepted `boem_ogora_completion_monthly_gas_volume_u32`. It has two primary uint32 series:
- the operator-reported monthly gas volume (MON_G_PROD_VOL, mcf);
- the oil volume (MON_O_PROD_VOL, bbl).

Both cover every producing oil-well and gas-well completion on the Gulf of America OCS, from the BOEM OGOR-A production records, with one production calendar year per sample. A row-aligned uint8 days-on-production series is auxiliary.

This is the first per-well hydrocarbon production microdata in the corpus. The only petroleum families already accepted are the EIA aggregate price and volume f64 series (`eia_petroleum_barrel_prices`, `eia_series_petroleum`). Novelty is labelled `new_source`, not the card's `new_modality`: the publisher and the quantity are new, but the modality (heavy-tailed integer administrative volumes) is not.

## Source and rights

- Source: BOEM Data Center, OGOR-A ASCII downloads, https://www.data.boem.gov/Main/OGOR-A.aspx
- Resources: 33 delimited zips, 198,625,176 bytes in total:
  - the decade files 1947-1979, 1980-1989 and 1990-1995;
  - one yearly file each for 1996 through 2025.
- Pins:
  - byte size and Last-Modified for each zip, in `resources.tsv`;
  - SHA-256 for each zip, in `checksums.sha256`.
  - The rolling current-year file `ogoradelimit.zip` is excluded.
- License: US federal government work, public domain (17 U.S.C. 105). The BOEM copyright page says: "Generally, materials produced by federal agencies are in the public domain and may be reproduced without permission." The exceptions it lists cover donated material, images and trademarks. The data.boem.gov Disclaimer adds accuracy caveats only, with no use restrictions.
- Privacy: no personal data is emitted. Operator names are business entities, and they are not emitted either.

## Shape and conversion

- Each zip holds one deflated text member: quoted CSV, 19 fields, no header.
- Rows kept: DAYS_ON_PROD 1..31 and PRODUCT_CODE O or G.
- Rows excluded, each counted in `ingest_stats.json`:
  - DAYS_ON_PROD = 0: 5,108,256 rows, essentially all with zero volume;
  - other product codes: 25,108 producing rows (S/T/U);
  - blank DAYS_ON_PROD: 13 rows, all with zero volume.
- The 9-digit zero-padded volumes are parsed as integers and stored unchanged as uint32 LE.
- Rows keep the native file order (month-major, then lease and completion); nothing is sorted.
- The decade files are split by the PRODUCTION_DATE year, and a yearly file must contain only its own year.
- Years with fewer than 1,000 retained rows (1947-1955, 2 to 911 rows) are dropped.

## Accepted output

| series | role | samples | values | bytes | zero fraction per year | max |
|---|---|---|---|---|---|---|
| `boem_ogora_completion_monthly_gas_volume_u32` | primary | 70 | 3,847,034 | 15,388,136 | 0.2-4.9% | 6,102,223 mcf |
| `boem_ogora_completion_monthly_oil_volume_u32` | primary | 70 | 3,847,034 | 15,388,136 | 0.9-19.7% | 1,440,467 bbl |
| `boem_ogora_completion_days_on_prod_u8` | auxiliary | 70 | 3,847,034 | 3,847,034 | n/a | 31 |

- Primary total: 7,694,068 values, 30,776,272 bytes.
- Years covered: 1956-2025.
- Sample size: minimum 1,866 values (1956), median 58,763, maximum 84,666.
- Records parsed: 8,982,554. Retained: 3,847,034 (2.26M O rows and 1.58M G rows, less the dropped early years).
- Strict v2: OK.
  - Gas: best_bf 1.88, top operation sparse_num. Nearest is `sec_midas_cancels_u32` (fdist 0.2016, d_bf 0.087, c_top3 0.095).
  - Oil: best_bf 2.50, top operation range_pack. Nearest is `gutendex_download_count_u32` (fdist 0.2652).
  - No redundant series, no sibling clones, no fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** re-run by me, verify_ok in 34 s. The pins hold, there were 0 csv fallbacks, and the re-derivation matches byte for byte.
- **build.sh:** local-only (size and sha256 pin check, then stdlib parse). No network, no credentials.
- **Bytes:** I decoded 8 years per series with struct `<I`.
  - Gas: 20.73% of values exceed 65535, and every year does. Nothing exceeds 2^24.
  - Oil: 1.56% of values exceed 65535; 58 of 70 years do. Not hollow, since the native field has 9 digits.
  - All 210 index rows match the bytes on disk (min, max, zero_count, value_count, sha256).
- **Units:** annual sums match published Gulf offshore output, which confirms mcf and bbl.
  - Gas: 5.26 Tcf in 1997, 2.26 Tcf in 2010, 0.76 Tcf in 2025.
  - Oil: 1.54M bbl/d in 2010, 1.95M bbl/d in 2025.
- **Natural records:**
  - The source file is month-major, as the builder claimed.
  - Repeated (lease, completion, month) keys (694 in 2010) are distinct producing intervals (PROD_INTERVAL_CD differs); there are 0 exact duplicate rows.
  - Excluded DAYS_ON_PROD=0 rows carry gas in only 12 of 110,604 records in 2010.
- **Rights:** I opened the boem.gov copyright page and the data.boem.gov Disclaimer myself.
- **Novelty:**
  - `novelty.py` term, type, instrument and archive searches: 0 hits apart from this candidate (the nomis "bsee" hit is the word "Jobseeker").
  - `novelty.py --url` crashes on the existing accepted recipe `exomol_trans_einstein_a_f32`, whose URL contains an unexpanded `${links[0]}`. I replaced that check with a manual host grep over datasets/, staging/ and attempts/: no hits.
  - Downstream le-u32 has no petroleum family.
- **Notes for the record (not blocking):**
  - The manifest and README say DAYS_ON_PROD=0 rows are "about two thirds" of records; the measured share is 57%.
  - The description's 1947-2025 span is qualified by the 1,000-row rule; the realized output is 1956-2025.
  - BOEM republishes the yearly files often (2007-2025 were re-stamped on 2026-12-15). A fresh `download.sh` will therefore fail loudly on drift until someone deliberately re-pins `resources.tsv` and `checksums.sha256`. Builds from the cached downloads stay reproducible.
