# CFTC legacy Commitments of Traders futures-only position counts, uint32: development report

## Outcome

Accepted `cftc_legacy_cot_futures_open_interest_u32`. It emits three published
contract-count columns from the CFTC legacy futures-only Commitments of Traders
(COT) annual history files:

- Open Interest (All)
- Noncommercial Positions-Long (All)
- Noncommercial Positions-Spreading (All)

Each column of each complete annual file 1998-2025 is one native little-endian
uint32 sample.

This is the first futures-positioning / open-interest family in the local and
downstream corpus. The nearest market-data families (Binance klines, order
books, trade ticks, SEC MIDAS message counts) record prices, quotes or message
volumes, not reportable-trader position totals.

Repair history:

- The card scoped 1986-2026 and proposed an i32 change-in-OI series. The change
  series was dropped as derivable from consecutive rows.
- Repair cycle 1 cut the scope to 1998-2025. CFTC states that grain positions
  before 1998 are in bushels. In those years 3,257 rows of 5,000-bushel grain
  markets were in thousand bushels, 5x the contract count.
- On the narrowed scope Strict v2 flagged these as sibling clones, and they
  were dropped:
  - Commercial Long, of Open Interest (fdist 0.094)
  - Noncommercial Short, of Noncommercial Long
  - Commercial Short, of Commercial Long

## Source and rights

- Source: CFTC Historical Compressed reports, Legacy, Futures Only,
  `https://www.cftc.gov/files/dea/history/deacotYYYY.zip`, 1998-2025.
- 28 zips, 36,399,593 bytes. The URL, size, Last-Modified and SHA-256 of each
  file are pinned in `sources.tsv`.
- Excluded files:
  - `deacot1986-1997.zip`: unit change. The CFTC page says "Beginning in 1998,
    Commitments of Traders grain data has been reported in contracts rather
    than bushels".
  - `deacot2026.zip`: partial, still republished weekly.
  - `deacot1986_2016.zip`: duplicate bundle.
- License: US Government work, public domain. CFTC Web Policy: "Government
  information at the CFTC website is in the public domain. Public domain
  information may be freely distributed and copied", with acknowledgement
  requested. COT figures are CFTC-compiled aggregate statistics, not
  third-party material. No personal data.

## Shape and conversion

- Natural record: one annual history file, which CFTC distributes as the
  history unit. Each file is a 129-column CSV member (`Annual.TXT`,
  `annual_2007.txt` or `annual.txt`), one row per (contract market, report
  date), in market blocks with dates descending.
- Per-market blocks (about 20-52 rows) and single report dates are below the
  sample floor. This matches the accepted release-file precedents SEC MIDAS
  quarterly, BOEM OGORA calendar year and ONS monthly files.
- Conversion: columns are located by stripped, case-folded header name. Each
  cell is stripped and must be an ASCII decimal integer ≤ 2^32−1. Values are
  packed `<I` in native row order.
- These are all fatal: blank or negative cells, wrong field counts, out-of-year
  dates, fewer than 1,000 rows, more than one member, a CRC error, and any
  THOUSAND BUSHELS row outside the three 1,000-bushel contracts where thousand
  bushels equals contracts (322 such rows, 1998-2010).
- Not emitted: change columns, short siblings, commercial long, nonreportable
  and total-reportable residuals, Old/Other crop splits, percentages, trader
  counts, concentration ratios and metadata.

## Accepted output

| Series | Samples | Values | Bytes | Min | Max | > 65,535 |
|---|---|---|---|---|---|---|
| `cot_open_interest_all_u32` | 28 | 248,420 | 993,680 | 97 | 17,721,954 | 45.8 % |
| `cot_noncommercial_long_all_u32` | 28 | 248,420 | 993,680 | 0 | 3,414,545 | 14.8 % |
| `cot_noncommercial_spreading_all_u32` | 28 | 248,420 | 993,680 | 0 | 4,347,758 | 7.0 % |

- Total: 84 samples, 745,260 values, 2,981,040 bytes.
- Sample size: 2,782 values (2001) to 17,316 values (2025, 413 markets), median
  7,601.5.
- Aggregate SHA-256 of samples concatenated in (series_id, year) order:
  `e8ec6c0543ce2c61c709721a247139fa26b1ffcd08d5dd04f0d4198c9f419367`.

Strict v2 (driver): STRONG, with no redundant series, sibling clones, fill or
interleave warnings.

| Series | Nearest family | fdist | best_bf |
|---|---|---|---|
| Open interest | `tr_train` CMS `Electron_eCorr` | 0.357 | 2.08 |
| Noncommercial long | `tr_ood` `metadata_count_u32` | 0.413 | 2.55 |
| Noncommercial spreading | local `ons_brazil_geracao_usina_hourly_generation_kw_i32` | 0.448 | 3.06 |

Caveats:

- Volume is small (about 3 MB), but it is the whole homogeneous population.
- The three series come from one table, so they are correlated row by row.
- Consolidated index rows (from 2010) are kept as published. For a handful of
  rows per year the long/short identity is off because of CFTC rounding.

## Judge checks

- `python3 tools/autocollect/gate.py staging/cftc_legacy_cot_futures_open_interest_u32`:
  PASS, no warnings.
- `bash staging/.../verify.sh`: OK. It re-parses every zip independently and
  compares every value, checks hashes, min/max and manifest counts, and rejects
  low-cardinality or duplicate samples.
- `download.latest.log` (13:06:40) postdates the last `download.sh` and
  `sources.tsv` edits (13:04). All 28 SHA-256 checks pass. The download
  directory holds exactly the 28 declared zips plus `observed_sha256.tsv`.
- `build.sh` only reads local zips. There is no network code and no credentials
  in any script.
- Bytes were inspected with stdlib `struct` on 1998, 2001, 2010, 2018 and 2025:
  - Value ranges, zero shares, distinct counts and high-byte use are as listed
    above.
  - The first 1998 OI value, 115,311, is CBT wheat on 1998-12-29, matching the
    README.
  - Fill stays below 80% (NC spreading has 18.5% zeros).
- Independent zip cross-check, all 28 years:
  - Zero duplicate (market code, date) keys.
  - OI = NC long + NC spreading + Comm long + NonRep long, and the matching
    short identity, hold exactly 1998-2009.
  - From 2010, 0-7 rows per year are off by more than 1, in years carrying
    87-212 consolidated rows.
  - The Contract Units vocabulary describes contract sizes, so positions are
    contract counts.
- Rights: opened the CFTC Web Policy page; the public-domain quote is confirmed.
  Opened the HistoricalCompressed page; the 1998 bushel-to-contract note and the
  early-data error note are confirmed.
- Novelty:
  - The breadth-key queries (`--type futures_open_interest`, `--instrument
    cftc_cot_legacy_futures_only`, `--archive cftc.gov/files/dea/history`)
    return 0 matches each.
  - `--url cftc.gov` and term searches find nothing beyond this candidate's own
    ledger row.
  - A grep of the downstream `numeric_datasets` and `transformer/source_data`
    trees and the downstream registry finds no CFTC/COT family.
  - `novelty.py --url` with a full URL crashes on an unrelated tool bug
    ("Invalid IPv6 URL" while parsing another recipe's URL).
