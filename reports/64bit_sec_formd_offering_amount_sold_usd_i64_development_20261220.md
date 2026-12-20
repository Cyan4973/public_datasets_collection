# SEC Form D offering amounts (whole USD) int64 development

## Outcome

Accepted `sec_formd_offering_amount_sold_usd_i64`. It holds two primary int64 series taken from the OFFERING.tsv table of every quarterly SEC DERA Form D data set from 2014q1 to 2026q3:

- `formd_total_amount_sold_usd_i64`: TOTALAMOUNTSOLD, Form D Item 13(b), the total amount already sold.
- `formd_total_offering_amount_usd_i64`: TOTALOFFERINGAMOUNT, Form D Item 13(a), the declared total offering size.

Form D is the notice filed for securities offerings exempt from registration (Regulation D and Section 4(a)(5)). Its issuers are start-ups, operating companies, real-estate vehicles and pooled funds. The amounts are self-reported whole US dollars.

The family is distinct from the existing SEC families. FSD financial-statement values, 13F and N-PORT holding market values, MIDAS message counts and CNS fails are different files and quantities. Form D amounts form a zero-inflated regime dominated by round numbers.

## Source and rights

- Source: https://www.sec.gov/data-research/sec-markets-data/form-d-data-sets. The listing has 53 zips; the 51 calendar quarters 2014q1..2026q3 are pinned. The legacy 2008q1 and 2012q1 bundles, which cover different periods, are excluded.
- Download: 51 zips, 158,174,118 bytes.
- Pins in `resources.tsv`, for each zip: URL, size, Last-Modified, OFFERING member path, CRC-32, compressed and uncompressed sizes. `download.sh` writes SHA256SUMS of the zips it fetched. Its log shows listing_links=53, pinned=51, pinned_not_listed=0.
- Rights: US federal government work. The sec.gov policy page (https://www.sec.gov/privacy), section Website Dissemination, says: "Information presented on sec.gov is considered public information and may be copied or further distributed by users of the web site without the SEC's permission." `download.sh` re-fetches the page and fails if the sentence is missing. The same basis was accepted for `sec_form13f_infotable_holding_value_usd_i64`.
- Safety: only two dollar-amount columns are emitted. Names, addresses, signatures and text fields are never emitted.

## Shape and conversion

- Natural record: one quarterly data set. Each sample holds one column's OFFERING rows (one Form D or D/A filing per row) in published order. D/A amendments are kept: 241,389 of 631,670 rows.
- Parsing: OFFERING.tsv is found by basename and streamed as bytes, split on newline and tab only. Columns are located by header name; the 41-column schema is identical across eras. Each value goes through `int()` and is packed as `array('q')` little-endian.
- Missing values:
  - Field-count rejects: 0.
  - Empty, decimal and malformed tokens: all 0.
  - 'Indefinite': present only in TOTALOFFERINGAMOUNT; 269,839 rows dropped and counted, never filled.
  - Zeros and placeholder magnitudes (999,999,750,000) are kept exactly as filed.
- Not emitted: TOTALREMAINING (offering minus sold) and MINIMUMINVESTMENTACCEPTED.
- Width: the field holds up to 12 digits. Values at or above 2^32 occur in all 51 quarters for both series, so int64 is the minimal lossless native integer width. The 13F precedent was accepted at 0.044% at or above 2^32.

## Accepted output

| series | samples | values | bytes | ≥ 2^32 | values per sample (min / median / max) | excluded |
|---|---|---|---|---|---|---|
| formd_total_amount_sold_usd_i64 | 51 | 631,670 | 5,053,360 | 3,663 (0.58%) | 8,680 / 12,281 / 18,558 | none |
| formd_total_offering_amount_usd_i64 | 51 | 361,831 | 2,894,648 | 731 (0.20%) | 5,471 / 6,758 / 11,506 | 269,839 Indefinite |

- Total: 102 samples, 993,501 values, 7,948,008 bytes. The gate reports a median of 9,103.5 values per sample.
- Strict v2 verdict: OK.
  - TOTALAMOUNTSOLD: best_bf 3.10, top operation zl.sparse_num, gap -2.44%, mode share 18.7% (zeros). Nearest family is pride_maxquant_proteingroups_run_intensity_i64 (fdist 0.259, d_bf 0.161).
  - TOTALOFFERINGAMOUNT: best_bf 3.75, top operation zl.tokenize_numeric_sorted, gap -1.48%. Nearest family is xatu_beacon_withdrawal_amount_gwei_u64 (fdist 0.273).
  - No redundant series, sibling clones, fill warnings or interleave warnings.
- README correction: filings per quarter range from 8,680 (2014q3) to 18,558 (2022q1), not 16,640 as the README says. The totals are correct.

## Judge checks

- `python3 tools/autocollect/gate.py staging/sec_formd_offering_amount_sold_usd_i64`: PASS, no warnings.
- `bash staging/.../verify.sh`: VERIFY OK. It re-derives all 51 quarters with a second, text-mode parser, compares bytes, sha256 and exclusion counts, and checks the manifest totals.
- Separate decode in /tmp: struct '<q' on 5 quarters per series gave plausible USD distributions. Amount sold is 10-20% zeros; 26-35% of amounts sold and about 47% of offering amounts are multiples of 100,000; no negatives. An independent csv.reader pass over the raw OFFERING.tsv for 2014q1, 2019q4 and 2024q4 matched both series exactly.
- Duplicates: all 631,670 accession numbers are unique across quarters. In 45.0% of offering rows the offering amount equals the same row's amount sold. The two are distinct Form D items with distinct regimes, and Strict v2 did not flag them as sibling clones, so both series are kept.
- Rights: I read the Website Dissemination sentence in the downloaded sec_privacy.html. The scripts contain no credentials, and no personal data is emitted.
- Novelty:
  - Term search (form-d-data-sets, formd, TOTALAMOUNTSOLD, TOTALOFFERINGAMOUNT, regulation d) matched only this candidate.
  - Breadth keys --type/--instrument/--archive: 0/0/0.
  - `novelty.py --url` crashed on a malformed URL in another recipe (a tool bug), so I grepped datasets/, staging/, attempts/ and pipeline/ instead: there is no other Form D recipe.
  - Label: new_quantity, because SEC whole-USD i64 families already exist.
