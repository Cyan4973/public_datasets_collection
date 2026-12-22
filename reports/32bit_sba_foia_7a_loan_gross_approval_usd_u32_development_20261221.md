# SBA 7(a) FOIA loan gross approval uint32 development

## Outcome

Accepted `sba_foia_7a_loan_gross_approval_usd_u32`. The recipe emits the gross approved principal, in whole US dollars, of every SBA-guaranteed 7(a) small-business loan in the U.S. Small Business Administration's 7(a) FOIA loan-level release as of 2026-09-30. There is one little-endian uint32 sample per approval fiscal year, FY1991 to FY2026.

This is the corpus's first loan-principal family at any width. Monetary amounts as a modality are already present at 32 bits (HMLR sale prices, FCC auction bids, RDW catalogue prices, FDIC deposits), so the novelty is a new quantity, not a new modality. Strict v2 measures the bytes as distinct from all of those families.

## Source and rights

- Source: data.sba.gov dataset "7(a) & 504 FOIA" (identifier SBA-OHA-2016-08-001), release asof_260930
- Files, sizes and sha256 (Last-Modified 2026-10-30):
  - `FOIA_7a_FY1991_FY1999_asof_260930.csv`: 146,535,485 bytes, `d28df8e5d78a7aedcfb03693c5d42f0f0a38557470b5c8201cafce326e5c567d`
  - `FOIA_7a_FY2000_FY2009_asof_260930.csv`: 318,696,252 bytes, `e0122bce7e468fc1c4bb6f0a24100bfa0ead8c6065332a2b28cb01671ba5273e`
  - `FOIA_7a_FY2010_FY2019_asof_260930.csv`: 255,300,948 bytes, `39aa32b71fb5dbb4bfb178c9b3d597c92bb6903622027c2f8360d13e57d0abb2`
  - `FOIA_7a_FY2020_Present_asof_260930.csv`: 188,484,797 bytes, `b56194df6da2c22c318fcfc9f8f087152bc54e2be391c4cc70316514c37ef8e6`
- Total download: 909,017,482 bytes. The 504 files are never fetched.
- License: the dataset page states "License U.S. Government Works" (publisher U.S. Small Business Administration). Federal works are public domain under 17 U.S.C. 105. download.sh aborts if that text disappears from the page.
- Privacy: the source rows carry borrower and bank names and addresses. Only the Program, GrossApproval and ApprovalFY columns are read, and only anonymous dollar amounts are emitted.

## Shape and conversion

- Natural record: one approved loan, which is one CSV row with one GrossApproval value.
- Sample: all 7(a) loans with one ApprovalFY, in published (approval-date) row order. This is the same one-year-cohort pattern as the accepted HMLR, RDW and FDIC SOD register families.
- Conversion: the decimal string (e.g. `150000.0`) is converted with `int()` and packed as uint32 LE.
- Drops: rows with cents (47, e.g. `131470.46`) and zero or negative amounts (3) are dropped and counted per FY in the index, never rounded or clamped. All of them fall in FY1991-FY2009, and the largest per-FY drop fraction is 0.022%. More than 1% dropped in any FY is fatal, and so is an unparsable amount.
- Left out: SBAGuaranteedApproval, a near-fixed-fraction sibling, is not emitted.
- Range: the program cap appears as a $2M ceiling in FY2002-FY2010 and $5M from FY2011. It is the same quantity under a policy change.

## Accepted output

- Primary samples: 36 (FY1991-FY2026)
- Primary values: 1,976,711
- Primary bytes: 7,906,844
- Minimum sample: 18,440 values (FY1991)
- Median sample: 51,881.5 values
- Maximum sample: 99,604 values (FY2007)
- Value range: 15 to 5,000,000. Per-FY medians run from $50,000 (FY2005-2008) to $323,700 (FY2021).
- Per-FY shares:
  - Values above 65,535: 37%-82%
  - Multiples of $1,000: 78%-91%
  - Single most common value: at most 12% in any FY
- Dropped rows: 47 with cents, 3 non-positive, 0 overflow, 0 non-7(a)
- Aggregate SHA-256 of the samples, concatenated in FY order: `df949ba62a6b6221007afd4e0832b0834f6f1c8fa8ce77b371843c549d313e60`
- Strict v2: OK and not redundant.
  - Nearest family: tr_train:wine_ph (fdist 0.171, d_bf 0.39, c_top3 0.44)
  - Next: tr_ood:level_size_lots (fdist 0.213)
  - Own best_bf 3.347, gap_pct -2.33
  - No sibling, fill or interleave warnings

## Judge checks

- `gate.py`: I re-ran it. PASS, no warnings.
- `verify.sh`: I re-ran it. It succeeded in 54 s, with an independent no-csv, no-Decimal re-derivation matching all 36 samples byte for byte and on sha256, min/max, distinct and drop counts, plus the manifest totals.
- Build scripts use only local files: build.sh and sba.py contain no network calls.
- Bytes: I decoded all 36 samples with `struct '<I'`.
  - Ranges, cap regime and round-number lattice match the claimed quantity.
  - The non-decreasing fraction is about 0.50 and adjacent repeats are 0.7-4.8%, so the values are in row order, not sorted.
  - The first FY1991 decoded values equal the first raw CSV GrossApproval fields, not the SBAGuaranteedApproval column.
- Dropped rows: I listed the cents rows in the FY1991-1999 file. They are genuine source cents amounts.
- Rights: I confirmed the license text on the cached page and on a live fetch of the dataset page.
- Novelty:
  - `novelty.py` URL and terms searches: only self matches.
  - type, instrument and archive search: 0/0/0.
  - The vocabulary has no loan-principal family.
  - The registry and ledger have no SBA, PPP or loan-amount entries.
- Known limitation: quarterly republication renames the files. A later release triggers a warning in download.sh, and the verify.sh manifest-total check then fails, so drift is flagged rather than silently accepted.
