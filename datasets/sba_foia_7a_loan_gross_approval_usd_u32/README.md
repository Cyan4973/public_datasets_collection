# SBA 7(a) FOIA loans: gross approval amount per fiscal year (uint32)

This recipe takes the gross approved principal, in whole US dollars, of every
SBA-guaranteed 7(a) small-business loan in the U.S. Small Business
Administration FOIA loan-level release, as of 2026-09-30. It writes one
little-endian uint32 sample per approval fiscal year, FY1991 to FY2026
(36 samples), with values in published row order.

- Source: https://data.sba.gov/dataset/7a-504-foia ("7(a) & 504 FOIA", identifier SBA-OHA-2016-08-001)
- License: the dataset page says "License U.S. Government Works". Works of the
  U.S. federal government are public domain (17 U.S.C. 105).
- Download: four CSVs, 909,017,482 bytes in total for asof_260930:
  - FY1991-1999: 146,535,485 bytes
  - FY2000-2009: 318,696,252 bytes
  - FY2010-2019: 255,300,948 bytes
  - FY2020-Present: 188,484,797 bytes
- Output (realized, asof_260930): 1,976,711 values, 7,906,844 bytes,
  36 samples. Each FY has 18,440 (FY1991) to 99,604 (FY2007) loans, with a
  median of 51,881.5. In total 50 rows were dropped across all FYs (47 with
  cents, 3 with zero or a negative amount, none over 2^32), and no FY drops
  more than 0.03%. FY2010-FY2026 have no drops.
- zlsim Strict v2 gate on the full output: verdict OK, not redundant. The
  nearest family is tr_train:wine_ph (fdist 0.171, but d_bf 0.39). Next is
  tr_ood:level_size_lots (fdist 0.213, d_bf 0.006, c_top3 0.187), which is
  not a clone.

## Material

`GrossApproval` is the total principal approved on one 7(a) loan:
- Range: $500 to $5,000,000. The program cap was $2M before 2010.
- 60-80% of values exceed 65,535, so the upper bytes of the uint32 are used.
- About 85% are multiples of $1,000. The most frequent values are 50k, 25k,
  10k, 150k and similar.

The amounts form a round-number lattice with a heavy tail, which is real
lending behaviour. Program-cap and loan-mix changes across years (SBA Express,
Low Documentation, Preferred Lenders and so on) are the natural evolution of
one quantity in one unit from one publisher pipeline. Each year is one sample.

`SBAGuaranteedApproval` is not emitted. It is a near-fixed-percentage sibling
of GrossApproval and would be flagged as a sibling clone. The 504 program
files have a different loan structure and are never downloaded.

## Privacy

The source rows include borrower and bank names and addresses, and some
borrowers are sole proprietors. The scripts read only `Program`,
`GrossApproval` and `ApprovalFY`, and write no text. The raw CSVs stay under
`.data/downloads/`.

## Scripts

- `download.sh`:
  - Resolves the current `asof_YYMMDD` suffix from the dataset page (the files
    are renamed every quarter) and checks the license text is still there.
  - Downloads the four 7(a) CSVs with resumable curl, keyed on the ETag.
  - Enforces the pinned sizes for asof_260930.
  - Fully validates each file: exact 42-column header, 42 fields per record,
    FY range, every FY present, parseable amounts, at least 100k rows.
- `build.sh` (`scripts/sba.py build`):
  - Reads the CSVs with stdlib `csv`, utf-8 with a latin-1 fallback.
  - Keeps `Program.strip() == "7A"` and groups by the `ApprovalFY` column,
    not by file.
  - Writes `samples/<id>/gross_approval_usd_u32/fyYYYY.bin` and
    `index/<id>/samples.jsonl`. Index rows carry the FY, per-FY drop counts,
    min/max, distinct count and sha256.
- `verify.sh` (`scripts/sba.py verify`):
  - Re-derives every sample with an independent quote-aware line/regex parser
    (no `csv`, no `Decimal`) and compares bytes, sha256 and the index fields.
  - Rejects degenerate FYs and checks the floors and the manifest totals.

## Missing values

A value is dropped and counted per FY, never rounded or clamped, when it is:
- a non-integral cents amount (about 1 row in 7,000 in probes, mostly early
  1990s),
- zero or negative,
- at least 2^32.

More than 1% dropped rows in any FY is fatal. An empty or unparsable amount,
or a malformed record, is fatal.

## Probe evidence (2026-12-21)

- HEAD requests confirmed the four sizes above (Last-Modified
  2026-10-30).
- Range probes at the head and tail of every file show that each file holds a
  single contiguous FY range, sorted by approval date.
- Twelve-megabyte probes:
  - FY1991: 18,440 loans, median $150,000.
  - FY2002: 25,785 loans, median $100,000.
  - FY2014: 25,552 loans, median $117,500.
  - FY2022: 13,867 loans in the partial window, median $196,800.
- Early Strict v2 gate on probe samples: verdict OK. The nearest family is
  hyperliquid level sizes (fdist 0.22, not a clone). The HMLR price-paid and
  RDW catalogue-price families are farther away.
