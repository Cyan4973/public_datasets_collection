# SEC Form D offering amounts (whole USD), int64

Two primary int64 series from the `OFFERING.tsv` table of every quarterly
SEC DERA **Form D data set** (2014q1 .. 2026q3, 51 quarters):

| series | source column | Form D item | kept rows |
|---|---|---|---|
| `formd_total_amount_sold_usd_i64` | `TOTALAMOUNTSOLD` | 13(b) total amount already sold | every filing |
| `formd_total_offering_amount_usd_i64` | `TOTALOFFERINGAMOUNT` | 13(a) total offering amount | filings with an integer amount ('Indefinite' excluded) |

Form D is the notice that issuers file for securities offerings exempt from
registration under Regulation D or Section 4(a)(5): private placements by
start-ups, operating companies, real-estate vehicles and pooled investment
funds. Each OFFERING row is one Form D or D/A filing. Amounts are
self-reported whole US dollars.

- One sample is one quarterly data set, for each column. Rows stay in
  published file order. D/A amendments are natural filings and are kept, not
  deduplicated.
- Each series holds one column. The two columns are never interleaved.
- `MINIMUMINVESTMENTACCEPTED` is not emitted. It has a small range and rarely
  needs 64 bits. `TOTALREMAINING` is not emitted either: it is
  offering − sold.

## Source and license

- Listing: <https://www.sec.gov/data-research/sec-markets-data/form-d-data-sets>.
  It links 53 zips. The legacy `2008q1` and `2012q1` bundles cover
  different periods and are excluded. The remaining 51 are calendar quarters,
  2014q1 .. 2026q3. 2026q2 and 2026q3 are served from
  `/files/datastandardsinnovation/...`, the others from
  `/files/structureddata/...`.
- `discover.sh` documents how the pins were resolved. It reads the listing
  page, sends a HEAD request per zip (Content-Length, Last-Modified), and
  range-fetches each zip's 64 KB tail to read the OFFERING.tsv entry from the
  central directory: member path, CRC-32, and both sizes. The results are in
  `resources.tsv`. sec.gov serves no ETag or checksum, so `download.sh`
  writes `SHA256SUMS` after the download.
- License: US federal government work. The sec.gov Website Dissemination
  policy (<https://www.sec.gov/privacy>) says: "Information presented on
  sec.gov is considered public information and may be copied or further
  distributed by users of the web site without the SEC's permission. Please
  consider appropriate citation to the SEC as the source." `download.sh`
  re-checks this sentence on every run.
- Access: anonymous HTTPS with a descriptive User-Agent, as SEC fair access
  requires. Override it with `SEC_USER_AGENT`. Requests are sequential,
  about 1 per second.
- Download: 51 zips totalling 158,174,118 bytes, plus two small HTML pages.

## Conversion

`scripts/formd_amount.py` is pure stdlib. `build` streams OFFERING.tsv, found
by basename inside the `<YYYY>Q<N>_d/` folder, as bytes and splits on
newlines and tabs only. Columns are located by header name. Each integer
token goes through `int()` and is packed as `array('q')` little-endian.
FORMDSUBMISSION.tsv is read for checks and diagnostics: filing dates must
fall inside the quarter, and rows are broken down into D vs D/A.

Missing-value policy, applied per column and recomputed by `verify` with an
independent text-mode parser:

- Rows whose field count differs from the header are rejected and counted.
  More than 0.05% of a quarter's rows is fatal.
- Empty tokens, `Indefinite`, decimal forms such as `125000.00`, and any
  other non-integer tokens are dropped and counted per category. Nothing is
  ever filled in.
- `Indefinite` is expected only in TOTALOFFERINGAMOUNT, where it covers about
  45–50% of rows. In TOTALAMOUNTSOLD it is fatal.
- Empty + decimal + malformed tokens above 1% of a quarter's rows are fatal.
  Probes of 2014q1 and 2026q3 found none.
- Zeros, negatives (none observed) and placeholder magnitudes such as
  999,999,750,000 are kept exactly as filed.

## Width

About 0.5–1% of TOTALAMOUNTSOLD values per quarter are ≥ 2^32: 86 of 11,259
in 2014q1, 106 of 15,952 in 2026q3, with a maximum of 7.2e11. SEC metadata
caps the field at 12 digits. TOTALOFFERINGAMOUNT has about 16 values ≥ 2^32
per quarter. Int64 is therefore the smallest lossless native integer width,
as in the accepted QCEW i64 recipe, but most upper bytes are zero.
`ingest_stats.json` and `samples.jsonl` give the ≥ 2^31 and ≥ 2^32 counts per
quarter. verify.sh fails if a series never reaches 2^32. Index min/max are
computed from the stored int64 values.

## Realized scope (build 2026-12-20)

| series | samples | values | bytes | ≥ 2^32 | excluded |
|---|---|---|---|---|---|
| `formd_total_amount_sold_usd_i64` | 51 | 631,670 | 5,053,360 | 3,663 (0.58%), in all 51 quarters | none (0 empty / decimal / malformed / Indefinite) |
| `formd_total_offering_amount_usd_i64` | 51 | 361,831 | 2,894,648 | 731 (0.20%), in all 51 quarters | 269,839 `Indefinite` |

Total: 102 samples, 993,501 values, 7,948,008 bytes. Quarters hold
8,680–16,640 filings each. No field-count rejects occurred. The largest value
is the 999,999,750,000 placeholder (2024q4), which is kept as filed.
TOTALAMOUNTSOLD has a mode share of 18.7% (zeros).

Local Strict v2 (`tools/autocollect/strict_v2.py gate`) gave the verdict OK,
with no sibling clone between the two series.

- Nearest neighbours of TOTALAMOUNTSOLD: PRIDE MaxQuant intensities i64
  (fdist 0.26, d_bf 0.16), beacon withdrawal gwei, and SEC FSD
  investment-owned principal (fdist 0.40, d_bf 0.04, c_top3 0.096; not a
  clone on fdist).
- Nearest neighbours of TOTALOFFERINGAMOUNT: beacon withdrawal gwei
  (fdist 0.27) and FSD principal (fdist 0.29).

## Novelty and risks

- No existing recipe, registry entry or ledger row uses the Form D data sets.
  The other SEC families hold different files and quantities: FSD financial
  statement values (`sec_fsd_2015q1_2024q4_numeric_values_i64`), 13F holding
  values (`sec_form13f_infotable_holding_value_usd_i64`), N-PORT holding
  values (f64), MIDAS and CNS fails (u32). BLS QCEW wages are also whole-dollar
  int64.
- Form D amounts are issuer-declared round-number targets and sales:
  zero-inflated, with about a third of values multiples of 100,000. Whether
  they separate from these families under Strict v2 has not been verified on
  bytes. Run `tools/autocollect/gate.py` after the first build. If
  TOTALOFFERINGAMOUNT is flagged as a sibling clone of TOTALAMOUNTSOLD, drop
  it.

## Scripts

- `download.sh`: listing and policy pages, then the 51 pinned zips.
  Downloads are resumable (`curl -C -`, stall-based abort) and each zip goes
  through `validate-zip`.
- `build.sh`: selftest, then `build`. Writes samples, `samples.jsonl` and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh`: independent re-derivation, count and degeneracy checks, and
  manifest totals.
- `discover.sh`: re-pins `resources.tsv` when the SEC adds quarters. Not
  part of the download or build path.
