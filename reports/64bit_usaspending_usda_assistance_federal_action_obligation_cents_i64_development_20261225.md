# USAspending USDA financial-assistance federal action obligation int64 development

## Outcome

Accepted `usaspending_usda_assistance_federal_action_obligation_cents_i64`, a single signed int64 series. Each value is the `federal_action_obligation` of one U.S. Department of Agriculture (toptier 012) financial-assistance prime transaction, stored as exact US cents. The transactions come from the USAspending.gov Award Data Archive "Full" files.

This is the first USAspending/FABS material in the corpus. It sits next to the accepted 64-bit monetary families (FEC operating expenditures, SECOP II contract values, IRS SOI totals) but is a different statistical regime:
- signed obligations and de-obligations (4.2% negative overall)
- dominated by Farm Service Agency program payments (about 84–96% of rows in the years profiled)
- state block and formula grants reaching up to 7.6e11 cents

## Source and rights

- Source: `https://files.usaspending.gov/award_data_archive/FY<YYYY>_012_Assistance_Full_<YYYYMMDD>.zip`. The current name is resolved per fiscal year with `POST https://api.usaspending.gov/api/v2/bulk_download/list_monthly_files/` `{agency:14, fiscal_year, type:"assistance"}`.
- Archives: 16 fiscal years, FY2007–FY2017 and FY2022–FY2026, regeneration 20261206, 2,358,183,531 bytes of zips.
  - Each archive's name, size, ETag, Last-Modified, sha256 and member CRC-32s are recorded in `downloads/<id>/provenance/FY<YYYY>.json` and in the index.
  - FY2018–FY2021, the four largest archives (1.74 GB), are deliberately not taken, to keep the download within budget.
  - The API lists no USDA assistance archive before FY2007.
- Definition (public data dictionary, fetched and checked by `download.sh`): "Amount of Federal government's obligation, de-obligation, or liability, in dollars, for an award transaction."
- License: U.S. Government work, not subject to copyright (17 U.S.C. 105), recorded as `LicenseRef-USGov-PD`.
  - The data.gov catalog entry "USAspending.gov Federal Award, Subaward, and Account Data" lists publisher Bureau of the Fiscal Service (Department of the Treasury), with access level public.
  - data.gov's policy states that federal data is in most cases offered free and without restriction.
  - This is the same basis as the accepted FEC recipe.
- Personal data: only the numeric amount is written. USAspending aggregates or redacts payments to individuals upstream (record_type 3).

## Shape and conversion

- Natural record: one agency fiscal-year Full assistance archive. Each archive holds 1..n CSV parts of up to 1M rows; the parts are read in numeric order and are never used as samples.
- The header is pinned to 116 columns: `federal_action_obligation` at index 6, `assistance_type_code` at index 85.

**Kept codes**
- Legacy: 02 block grant, 03 formula grant, 04 project grant, 05 cooperative agreement, 06 direct payment for specified use, 10 direct payment with unrestricted use, 11 other.
- FABS: F001 GRANT, F002 COOPERATIVE AGREEMENT, F006 DIRECT PAYMENT FOR SPECIFIED USE, F007 DIRECT PAYMENT WITH UNRESTRICTED USE, F010 OTHER FINANCIAL ASSISTANCE.
- Every F-code row is checked against the `assistance_type_description` published on the same row. An unknown code or a description mismatch is fatal.

**Dropped codes**, counted per code:
- 07/F003 direct loans and 08/F004 loan guarantees: their obligation field holds subsidy cost.
- 09 insurance.
- F009 property: non-cash.
- -1: published as "NOT SPECIFIED".

**Conversion and missing values**
- Each amount is `Decimal(token) * 100` with an integrality assert, written as little-endian int64.
- Zeros and negatives are kept. Nothing is sorted or deduplicated.
- Malformed rows are fatal above 0.01% of a year's rows. Blank amounts on kept rows are fatal above 1% of kept-type rows.
- Realized: 0 malformed rows, 0 blank codes, 0 blank amounts.

## Accepted output

- Data rows scanned: 21,666,390
- Kept: 20,178,986. By code: 06=8,445,085, 10=9,319,911, 11=1,776,696, 04=343,560, 03=141,328, 05=74,164, 02=991, F001=2,898, F002=1,170, F006=13,436, F007=57,216, F010=2,531.
- Dropped: 07=800,057, 08=671,061, 09=9,065, F003=2,777, F004=4,324, F009=2, -1=118.
- Primary samples: 16
- Primary values: 20,178,986
- Primary bytes: 161,431,888
- Minimum sample: 34,915 values (FY2007)
- Median sample: 1,133,952 values
- Maximum sample: 3,043,890 values (FY2022)
- Negatives: 847,127 (0.29% in FY2010 to 8.70% in FY2024)
- |v| ≥ 2^31: 9,522, present in every year
- Range: −200,000,000,000 cents (FY2023) to 760,178,678,713 cents (FY2015)
- Aggregate decoded SHA-256 of the samples concatenated in FY order: `488f2c16e35caef2b9c66f3e74e7eed162c3b4f8e0581ae9fe619d6f2b741239`

## Judge checks

- **Mechanics:** `gate.py` PASS with no warnings.
- **Reproducibility:** I ran `verify.sh` myself and it passed. It independently re-derived all 20,178,986 values (own ZIP/ZIP64/inflate reader with CRC checks, latin-1 decoding, string-arithmetic cents parser) and matched every count in the index and the manifest totals. `build.sh` and its scripts make no network calls.
- **Bytes:** I unpacked all 16 samples with `struct`.
  - Not sorted (adjacent non-decreasing ≈ 0.50) and not degenerate (adjacent-equal ≤ 0.8%, most common value ≤ 2.64% of a year, 23k–895k distinct values per year).
  - Magnitudes span about 10 decades per year. Nothing reaches 2^40, but i32 cannot hold the 9,522 large values, so int64 is the honest native width.
- **Lattice drift:** the whole-dollar share falls from about 100% (FY2007–2016) to 16% (FY2026). I profiled the FY2010 and FY2026 archives directly.
  - FY2010 is FSA Direct & Counter-cyclical payments (record_type 2, 100% whole dollars).
  - FY2026 is mostly Supplemental Disaster Relief and Farmer Bridge payments (record_type 3, 15% whole dollars).
  - Every kept row has action FY equal to the archive year and awarding agency 012.
  - Conclusion: one field becoming more precise with program mix (dollars are a sub-lattice of cents), not mixed regimes.
- **Rights:** I read the fetched data.gov catalog page (publisher Bureau of the Fiscal Service, access public, no license field) and data.gov's policy page (federal data free and without restriction, 17 U.S.C. § 105). No credentials in any script.
- **Novelty:**
  - `--terms` matches only this recipe and an unrelated staging JSON draft.
  - `--type`, `--instrument` and `--archive` each return 0.
  - `--url` crashes on an unrelated recipe's URL (known tooling bug), so I checked by manual grep: no `usaspending` in `datasets/`.
  - Downstream `nih_award_amount_u64` is a different source (NIH RePORTER).
  - Strict v2 verdict OK. The nearest family is FEC oppexp (fdist 0.248, c_top3 15.1%), not a clone.
- **Documentation nits (not blocking):**
  - `[processing].summary` and the `build.sh` header comment list only the legacy codes 02..11; the F-codes are documented in `filtering` and `deterministic_notes`.
  - The manifest's "top sub-agencies in probes" line (NRCS, RHS, Forest Service, NIFA) describes the scout's prefix probe. Realized rows are dominated by the Farm Service Agency.
