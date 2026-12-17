# SEC Form 13F information-table position value int64 development

## Outcome

Accepted `sec_form13f_infotable_holding_value_usd_i64`. It holds the reported market value of every Section 13(f) security position, in whole US dollars, from all 16 dollar-era SEC DERA Form 13F data sets.

This family is distinct from the accepted SEC recipes:
- `sec_fsd_2015q1_2024q4_numeric_values_i64` holds XBRL financial-statement facts filed by issuers.
- `sec_midas_stock_day_cancel_messages_u32` holds exchange message counts.
- `sec_submissions_largecap_bundle` holds filing metadata.

This recipe instead holds the position values that about 7,000 to 9,700 institutional investment managers report each window in their 13F-HR information tables.

## Source and rights

- Source: <https://www.sec.gov/data-research/sec-markets-data/form-13f-data-sets>. These are the official SEC zips; the two newest live under `/files/datastandardsinnovation/`.
- Data sets: `2023q1`, `2023q2`, `2023q3`, `2023q4`, `01jan2024-29feb2024`, then eleven 3-month windows through `01sep2026-30nov2026`. The windows are contiguous.
- Compressed bytes: 1,346,933,898 across 16 zips of 68.9 to 109.1 MB.
- Pinning: `resources.tsv` pins each zip's URL, Content-Length, Last-Modified, INFOTABLE member path, member CRC-32 and uncompressed size. `download.sh` writes SHA256SUMS.
- License: US federal government work. The sec.gov "Website Dissemination" statement says: "Information presented on sec.gov is considered public information and may be copied or further distributed by users of the web site without the SEC's permission. Please consider appropriate citation to the SEC as the source." `download.sh` re-fetches the page and fails if the statement is missing. This is the same basis as the accepted `sec_midas` recipe.

## Shape and conversion

One sample is one published data set's `INFOTABLE.tsv`, the SEC's versioned release unit for one filing window. Its `VALUE` column is kept in file order, which is grouped by accession number.

**Conversion.**
- The member is streamed as bytes and split on `\n` (stripping a trailing `\r`) and on tab only.
- Every row must match the header's field count.
- `VALUE` is located by header name, parsed with `int()`, and written as explicit little-endian int64.
- No rescaling, sorting or column mixing is done. SSHPRNAMT, voting-authority and text columns are not emitted.

**Unit gate.** VALUE was reported in thousands before 2023-01-03 and in whole dollars after. Each zip must pass two checks, and either failure is fatal:
- its own `FORM13F_metadata.json` and readme must contain "rounded to the nearest dollar";
- every `SUBMISSION.tsv` filing date must be on or after 2023-01-03.

The 39 pre-2023 data sets are excluded by construction.

**Kept as published.**
- 13F-HR/A amendments, which are 3.9% to 11.7% of rows.
- A shrinking minority of filers that still report VALUE in thousands. The README and manifest quantify these per window.

## Accepted output

- Primary samples: 16
- Primary values: 52,215,190
- Primary bytes: 417,721,520
- Minimum sample: 2,672,308 values (2023q2)
- Median sample: 3,278,515 values
- Maximum sample: 4,234,472 values (01sep2026-30nov2026)
- Field-count rejects, missing and malformed VALUE, and unmatched accessions: 0 in every data set
- Negative values: 0
- Zero values: 7,362 to 55,712 per sample
- Values at or above 2^32: 23,019 (0.044%); at or above 2^31: 55,130 (0.106%). Every sample has values at or above 2^32.
- Per-sample maxima: 1.58e11 to 5.53e11 USD
- Per-sample medians: 235,513 to 459,516 USD
- Distinct values: 1.30M to 2.08M per sample
- Filing dates: 2023-01-03 to 2026-11-30, all inside their window
- Strict v2: STRONG. The nearest family is `covid19_demographics_population_i64` at fdist 0.42 (d_bf 0.32, c_top3 0.32). Best brute-force ratio is 2.82 with top operation `zl.sparse_num`, and gap_pct is -4.85. There were no redundant, sibling-clone, fill or interleave flags.

## Judge checks

- **Gate.** `python3 tools/autocollect/gate.py staging/sec_form13f_infotable_holding_value_usd_i64` passed with no warnings.
- **Verify.** I ran `bash staging/.../verify.sh` myself: VERIFY OK, exit 0, 118 s. It runs zip testzip, and the independent text-mode re-parse matched all 16 samples byte for byte. sha256, counts, min/max/median/distinct and manifest totals all agree.
- **Bytes.** I read all 16 samples with `array('q')` in `/tmp/autocollect/<id>/`.
  - The log10 histogram is roughly lognormal, peaking at 1e5 to 1e6, with a tail to 1e11.
  - Bytes needed per value range from 0 to 5; the high 3 bytes are always zero, which is intrinsic to dollar amounts.
  - Zeros are the most common value, at 0.2-1.6%; no value dominates.
  - 2-5% of values above 1e4 are multiples of 1000 (filer rounding).
  - Repeated 6-value windows: 0.8-3.4% within a sample and 1.0-4.1% shared with the previous sample.
- **Homogeneity.** I recomputed per-filing median VALUE/SSHPRNAMT from the 2023q1 and 01sep2026-30nov2026 zips. The distribution is clearly bimodal: dollar filers sit near 10^1.5 to 10^2 USD per share, and thousands filers near 10^-1.5. Thousands-mode rows are about 20% in 2023q1 and about 3.8% in the newest window. This filer-error noise is in the official field and in every window, and nothing marks it. Filtering or rescaling would be a local heuristic invention, so I judged keeping it as published, with disclosure, to be acceptable.
- **Rights.** I opened the fetched `sec_privacy.html` and confirmed the Website Dissemination text. The readme DISCLAIMER concerns accuracy only. The scripts contain no credentials, and only the numeric VALUE column is emitted.
- **Novelty.** Search for `13f`, `infotable`, `sshprnamt` and `form13f` matched only the candidate; the other hits were accidental hex substrings. The `--type`, `--instrument` and `--archive` searches each returned 0. `novelty.py --url` crashes on a malformed URL inside an existing recipe, which is a tool bug, so I grepped manifests for `sec.gov` instead: only `sec_fsd`, `sec_midas` and `sec_submissions` matched, and all three are other products and quantities.
- **Natural record.** One sample per compiled periodic data set matches the accepted `sec_fsd` (quarterly `num.txt`) and `sec_midas` (quarterly release) precedents. The 16 samples are the full homogeneous population.
