# IRS SOI Form 990 extract: total revenue and end-of-year total assets (int64 USD)

Per-return financial totals of US tax-exempt organizations that file the
full Form 990, from the IRS Statistics of Income (SOI) *Annual Extract of
Tax-Exempt Organization Financial Data*, returns filed in calendar years
2012 .. 2025. Two primary series, one little-endian signed int64 sample per
annual extract file per column, rows in IRS published order:

| series | source column | quantity |
|---|---|---|
| `eo990_total_revenue_usd_i64` | `totrevenue` | Form 990 Part I line 12 total revenue (flow), whole USD, signed |
| `eo990_total_assets_eoy_usd_i64` | `totassetsend` | Form 990 Part X line 16 end-of-year total assets (stock), whole USD, signed |

- Source page: https://www.irs.gov/statistics/soi-tax-stats-annual-extract-of-tax-exempt-organization-financial-data
- Files: `https://www.irs.gov/pub/irs-soi/{12..17}eofinextract990.zip` and
  `{18..25}eoextract990.zip` (14 zips, 690,585,143 bytes). The 990-EZ and
  990-PF extracts on the same page are excluded.
- Pins: `resources.tsv` holds URL, size, Last-Modified, member name, layout,
  member CRC-32 and sizes, and a sha256 column (all 14 pinned 2026-12-22 from the first validated download). `discover.sh` re-derives
  everything except sha256 using small HEAD and tail-range requests.

## Rights

US federal government work. The IRS.gov *Use of content* page
(https://www.irs.gov/about-irs/use-of-content-from-irsgov, fetched
2026-12-22) says: "Content on this website that was created or maintained by
federal employees in the course of their duties is not subject to copyright
and may be freely copied. Credit is requested." `download.sh` re-fetches the
page and fails if the sentence is gone. 17 U.S.C. 105 also applies.

Supporting evidence: data.gov's catalog entry
https://catalog.data.gov/dataset/tax-exempt-organizations-except-private-foundations
lists the publisher as "Statistics of Income (SOI) | Department of the
Treasury" with Access Level `public`. That entry covers the SOI
exempt-organization study rather than these exact zip files, so it supports
the claim but is not the primary grant.

Credit the IRS Statistics of Income Division as the source.

Form 990 returns are public by statute (26 U.S.C. 6104). The rows are
organization-level returns, and EINs and all text columns are never written.

## Upstream layouts (probed 2026-12-22)

| years | member | layout |
|---|---|---|
| 2012 | `py12_990.dat` | single-space separated, CRLF, 62-column older layout (`EIN tax_prd ... totrevenue ... totassetsend ...`) |
| 2013-2014 | `py13_990.dat`, `py14_990.dat` | single-space separated, CRLF, 245 columns |
| 2015-2017 | `NNeofinextract990.dat` | single-space separated, CRLF, 246 columns (leading `elf` E/P flag) |
| 2018-2023 | `NNeoextract990.csv` | comma CSV, CRLF, UTF-8 BOM, 246 columns (251 in 2020) |
| 2024-2025 | `NNeoextract990.csv` | comma CSV, CRLF, no BOM, 246 columns |

Columns are located by lower-cased header name, so the layout drift does not
matter. Two traps came up in probing:

- The 2014 `.dat` file has rows with an empty last field. If you split on
  runs of whitespace, those rows lose a field. The recipe splits `.dat`
  lines on a single space byte only, so an empty field keeps its slot.
  `csv.reader`/`str.split()` would be wrong here.
- The 2020 CSV has quoted fields such as `","`. The build uses `csv.reader`,
  and verify uses its own quote-aware splitter.

The 2012 file mostly covers returns for tax periods ending in 2011. Later files
are mostly the previous tax year. Each file is all full Form 990 returns the
IRS processed in that calendar year, and that release unit is the sample.

## Policy

- Every data row is kept in published order. Duplicate, amended and
  multi-period returns are kept as published, with no deduplication within
  or across years.
- Any row whose field count differs from the header's is **fatal**. Nothing
  is skipped.
- Cells are stripped of spaces and tabs. An empty cell is a missing value: it
  is dropped and counted per file and per column (`missing` in the index and
  in `filtered/<id>/ingest_stats.json`). More than 1% blank cells in a file is
  fatal. 2023 has `" "` cells in other columns, and 2022/2025 have empty
  cells in flag columns. No blank target cell was seen in the probed heads.
- Any non-integer token (decimal point, exponent, currency sign, text) is
  **fatal**, with one narrow, bounded exception. Nothing is coerced.
- The exception: 2021-2025 each publish exactly one `totassetsend` cell as a
  truncated spreadsheet exponent (`1.00652E+11`, `1.09337E+11`,
  `1.15569E+11`, `1.07958E+11`, `1.13535E+11`: the largest filer, with
  6 significant digits). The exact dollar value is unrecoverable, so the
  cell is **dropped**, never rounded. It is counted as
  `lossy_exponent_dropped` in the index and `ingest_stats.json`, and the
  line and token are listed there. Only the pattern `d.dddE+dd` qualifies,
  and more than 2 such cells per column per file is fatal. `totrevenue` has
  none. This removes 5 of 4,394,530 total-assets values, including the
  largest true value in each of those years, so the 2021-2025 total-assets
  maxima understate the real top filer.
- Zero and negative values are kept. Negative total revenue is legitimate
  (net investment or sales losses). A few negative total-assets values exist
  as published.
- Width evidence goes to the index (`ge_2_31`, `ge_2_32`, `negatives`) and to
  `ingest_stats.json` (`share_ge_2_31`, `share_ge_2_32`, `share_negative`,
  `share_zero`, `share_nonzero_mult_1000`). Min/max are computed from the
  stored int64 values.

## Conversion

1. `download.sh` fetches the landing page (checks that the 14 pinned URLs are
   still listed) and the copyright page. It then fetches each zip with
   resumable curl (`-C -`, `--speed-limit 1024 --speed-time 120`, no
   `--max-time`) into a `.part` file. It checks the size, the single member
   name, the central-directory CRC-32 and sizes, fully re-inflates the member
   (zipfile CRC check), and checks that the header has both columns and
   >= 100,000 lines. It enforces a sha256 pin if present and writes
   `SHA256SUMS`.
2. Pinning sha256. All 14 sha256 pins were filled on 2026-12-22 from the
   first driver download (`python3 -I scripts/eo990.py pin-sha256
   --resources resources.tsv --downloads $DATA_DIR/downloads/<id> --sums
   $DATA_DIR/downloads/<id>/SHA256SUMS`). That command only fills empty
   cells and only for zips that pass the CRC/size pins. `download.sh` now
   enforces them, and `build.sh` and `verify.sh` refuse any zip without a
   matching pin, so an IRS corrected re-issue fails loudly. If the IRS
   re-issues a file, re-pin deliberately after reviewing it.
3. `build.sh` streams each member without extracting it to disk (members are
   60-247 MB uncompressed). It applies the policy above and writes
   `samples/<id>/<series>/irs_eo990_extract_<year>.bin` (raw `<q`),
   `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
4. `verify.sh` re-derives every sample with an independent parser (only the
   token classifier `classify()` and its thresholds are shared with build): its own
   ZIP central-directory parse, raw zlib inflate with CRC-32 and length
   check, and its own line splitter and quote-aware CSV splitter. It compares
   bytes, sample sha256, row and blank counts, min/max, negative and
   >= 2^31 / >= 2^32 counts, and the manifest totals. It rejects samples with
   < 1000 values, < 500 distinct values, one value filling > 50%, or a
   constant sample, and it rejects a series with no value >= 2^32.

## Realized scope (build 2026-12-22)

28 samples (14 annual files x 2 columns), 8,789,055 int64 values,
70,312,440 bytes. Per file: 273,971 (2020) .. 364,125 (2025) returns, median
305,962 values per sample.

| series | samples | values | bytes | negatives | >= 2^31 | >= 2^32 | zero | blank dropped | exponent dropped | min | max |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `eo990_total_revenue_usd_i64` | 14 | 4,394,530 | 35,156,240 | 20,181 (0.46%) | 2,013 (0.046%) | 713 (0.016%) | 0.97% | 4 (2022) | 0 | -714,218,363 | 82,490,440,881 |
| `eo990_total_assets_eoy_usd_i64` | 14 | 4,394,525 | 35,156,200 | 5,823 (0.13%) | 5,230 (0.12%) | 2,225 (0.051%) | 0.89% | 4 (2022) | 5 (2021-2025) | -413,742,609 | 90,967,341,073 |

Zero field-count mismatches and zero blank lines in all 14 files. Every
file has values >= 2^32 in both columns. Negatives rule out unsigned
storage, and values up to 9.1e10 rule out int32, so int64 is the minimal
native width. Values >= 2^32 are rare, though: the bulk of each sample would
fit in 32 bits. Per sample, distinct values are 250k-336k and the most
common value (0) fills at most 1.2%. Only 0.2-0.6% of nonzero values are
multiples of 1000, so the data are exact-dollar rather than rounded.

Strict v2 (`tools/autocollect/strict_v2.py gate`, run by the builder)
returned verdict OK: no redundant series and no sibling clones. Both series
have nearest neighbour `sec_fsd_usd_stockholders_equity_i64`, at fdist 0.27
(revenue) and 0.36 (assets), d_bf 0.09 / 0.07 and c_top3 0.26 / 0.24, so it
is not a clone. Best depth-3 ratio is 2.79 (revenue) and 2.73 (assets),
with top op `zl.sparse_num`.

## Novelty and nearest families

New source. No local recipe, draft, registry or downstream hit exists for
IRS SOI / Form 990 (`novelty.py --terms irs-soi eoextract eofinextract
tax-exempt nonprofit "form 990"`). The nearest int64 USD families are
`sec_form13f_infotable_holding_value_usd_i64` (exact-dollar lognormal,
closest), `sec_formd_offering_amount_sold_usd_i64` (round amounts),
`bls_qcew_county_quarterly_wages_i64` and `sec_fsd_*`.

The card allowed dropping `totassetsend` if Strict v2 rated it a sibling
clone of `totrevenue`. It did not (see above), so both are kept: one is a
flow (revenue, signed, ~0.5% negative) and the other a stock (balance-sheet
assets, roughly 1.6x higher median, about 3x as many values >= 2^32).
