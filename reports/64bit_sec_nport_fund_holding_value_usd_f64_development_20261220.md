# SEC Form N-PORT fund holding value (USD) float64 development

## Outcome

Accepted `sec_nport_fund_holding_value_usd_f64`. Each sample is the
`FUND_REPORTED_HOLDING.CURRENCY_VALUE` column of one SEC DERA Form N-PORT
quarterly data set: the value in US dollars (Form N-PORT Item C.2.c) of each
portfolio position reported by registered investment companies and ETFs in
their monthly NPORT-P reports. The column is stored as native little-endian
IEEE-754 float64.

This is the first N-PORT family in the corpus. The nearest related family,
`sec_form13f_infotable_holding_value_usd_i64`, holds 13F institutional-manager
positions as whole-dollar int64. That is a different form, a different filer
population, and a different lattice. N-PORT values are decimal dollars at cent
precision and are signed, because derivatives, shorts and TBA sales can be
negative.

## Source and rights

- Source: <https://www.sec.gov/data-research/sec-markets-data/form-n-port-data-sets>
  (28 quarterly zips listed, 2019q4 .. 2026q3)
- Selected: every Q2 and Q4 data set from 2019q4 through 2026q2 (14 of 28)
- Fetched bytes: 3,618,972,794 by range requests (central directory, the small
  leading members, and the holding member), against 5,574,826,566 bytes for the
  full zips
- Pinning: `resources.tsv` records, per data set, the zip size
  (Content-Range total), Last-Modified, the central-directory offset and size,
  the member offset, the local-header length, the compressed and uncompressed
  sizes, and CRC-32
- License: US federal government work. The sec.gov Website Dissemination
  policy (<https://www.sec.gov/privacy>) says: "Information presented on sec.gov
  is considered public information and may be copied or further distributed by
  users of the web site without the SEC's permission." This is the same basis
  as the accepted 13F recipe, and `download.sh` re-checks the sentence.

## Shape and conversion

- Natural record: one published quarterly data set's `FUND_REPORTED_HOLDING.tsv`
  (`sec_nport_published_quarterly_data_set_fund_reported_holding`), following
  the 13F precedent.
  - Filings average about 400 holdings, so per-filing samples would fall below
    the 1,000-value median floor.
  - In the published file, rows of different filings are interleaved in blocks.
- Conversion:
  - The raw deflate stream is inflated incrementally and split on tab only.
  - `CURRENCY_VALUE` is located by header name.
  - Each value must be a signed plain decimal. It is parsed with `float()` and
    packed as float64 little-endian. Nothing is rescaled or converted.
- Unit gate, checked for every data set:
  - `nport_metadata.json` defines CURRENCY_VALUE as NUMBER(36,12) "Value".
  - The readme row reads `CURRENCY_VALUE Value NUMBER(36,12) Y C.2.c`.
  - An empirical net-asset consistency test compares non-USD holdings with the
    filing's USD holdings: 0.9% of tested rows were inconsistent in 2019q4, and
    at most 0.1% in every later data set.
- Missing values: blank values are dropped and counted (0.03-0.11% of rows).
  There were 0 field-count rejects and 0 malformed tokens. Zeros and negatives
  are kept.
- Excluded: BALANCE, PERCENTAGE, EXCHANGE_RATE and the text columns.
- Amendments: NPORT-P/A rows are kept as published. In 2024q2 they are 22% of
  rows, mostly restating NOV-2023 reports whose originals sit in an unselected
  data set.
- Duplicates: 0 accessions are shared between the 14 samples, and no data set
  has a duplicate HOLDING_ID.

## Accepted output

| data set | values | negatives | zeros | max (USD) |
|---|---:|---:|---:|---:|
| 2019q4 | 2,936,630 | 112,287 | 11,069 | 2.975e10 |
| 2020q2 | 4,054,233 | 127,391 | 12,170 | 3.529e10 |
| 2020q4 | 4,405,049 | 123,679 | 17,824 | 4.999e10 |
| 2021q2 | 4,344,930 | 122,477 | 14,844 | 5.203e10 |
| 2021q4 | 4,497,886 | 122,938 | 15,147 | 6.280e10 |
| 2022q2 | 5,380,269 | 122,298 | 18,639 | 7.815e10 |
| 2022q4 | 5,223,870 | 114,162 | 22,183 | 6.290e10 |
| 2023q2 | 5,396,644 | 120,471 | 25,224 | 7.672e10 |
| 2023q4 | 5,200,077 | 112,421 | 21,733 | 7.918e10 |
| 2024q2 | 6,670,256 | 110,611 | 24,405 | 9.826e10 |
| 2024q4 | 5,078,298 | 125,015 | 23,651 | 1.067e11 |
| 2025q2 | 5,407,654 | 140,389 | 28,201 | 1.054e11 |
| 2025q4 | 5,103,688 | 139,404 | 32,031 | 1.356e11 |
| 2026q2 | 5,345,351 | 169,314 | 34,090 | 1.278e11 |

- Primary samples: 14
- Primary values: 69,044,835
- Primary bytes: 552,358,680
- Minimum sample: 2,936,630 values (2019q4)
- Median sample: 5,151,882.5 values
- Maximum sample: 6,670,256 values (2024q2)
- Distinct values per sample: 2,680,295 - 4,713,507
- Top-value share: at most 0.64% (the top value is 0.0)
- Magnitude span: 13.1 - 18.7 decades
- Strict v2: OK. The nearest family is
  `bkg_igs_galileo_broadcast_ephemeris_f64:galileo_inav_cuc_rad_f64`
  (fdist 0.165, d_bf 0.73, c_top3 0.74). The best depth-3 ratio is 1.71
  (`zl.tokenize_numeric`) and the production gap is +6.98%.

## Judge checks

- `python3 tools/autocollect/gate.py staging/sec_nport_fund_holding_value_usd_f64`
  passed with no warnings.
- The judge ran `bash staging/sec_nport_fund_holding_value_usd_f64/verify.sh`
  independently. It exited 0 with `VERIFY OK samples=14 bytes=552358680`:
  every member was re-inflated with CRC-32 checked, and the second parser
  matched every sample byte for byte.
- `build.sh` uses only local files, and the parser makes no network calls.
- Bytes:
  - Inspected with `struct`. The values are little-endian binary64 on a cent
    lattice (at least 99.9% of values).
  - The judge's own stdlib parser matched the first 447,762 2024q4 values
    exactly against the raw TSV.
  - The 2026q2 extremes are real positions: NVIDIA $127.8B (733M shares, about
    $174/share), Apple $118B, and short MBS TBA sales.
  - One as-filed outlier was found: a KRW cash balance of -1.25e10 at -307% of
    net assets.
- Unit:
  - The judge read the readme row "CURRENCY_VALUE Value NUMBER(36,12) Y C.2.c"
    in the 2024q4 prefix.
  - The judge's own consistency test flagged 3 of 41,295 non-USD rows.
  - JPY check: 46,100 shares = $841,799.77 at 152.325 JPY/USD, about
    ¥2,781/share, which fits a USD value.
- Rights: the Website Dissemination sentence was confirmed verbatim in the
  downloaded `sec_privacy.html`.
- Novelty:
  - `novelty.py --url` crashed on an unrelated recipe URL ("Invalid IPv6 URL";
    a tooling bug to fix).
  - Re-run through a guarded wrapper in /tmp, it found no N-PORT recipe in
    `datasets/`, `staging/`, the registry, the ledger or downstream.
  - `--type institutional_holding_market_value` matches only the 13F i64
    family.
- Minor documentation nits, not blocking:
  - The manifest's "(grouped by accession)" is loose, since filings are
    interleaved in blocks.
  - The README caveat says "spans about 10 decades"; the realized span is 13-19
    decades.
