# SEC Form 13F information-table share counts (SH rows), 2014q1–2022q4, uint32: development

## Outcome

Accepted `sec_form13f_2014_2022_infotable_position_shares_u32`. It holds the number of shares in every equity position (`SSHPRNAMTTYPE = SH`) reported in Form 13F-HR information tables, taken from the 36 thousands-era SEC DERA Form 13F quarterly data sets 2014q1..2022q4. Each sample is one data set.

This family is distinct from the accepted `sec_form13f_infotable_holding_value_usd_i64` in three ways:

- **Files.** That recipe pins only the 2023q1+ dollar-era zips; this one pins only 2014q1..2022q4, so no file is shared.
- **Quantity.** That recipe emits `VALUE`, a market value in USD. This one emits `SSHPRNAMT`, a share count with no price factor and heavy round-lot structure.
- **Width.** That recipe is 64-bit; this one is 32-bit.

The accepted MOSAiC Riegl Z (i32) and reflectance (i16) pair is the precedent for a same-product, disjoint-file, different-quantity sibling.

## Source and rights

- **Source.** SEC DERA Form 13F Data Sets: https://www.sec.gov/data-research/sec-markets-data/form-13f-data-sets
- **Zips.** 36 zips `YYYYqN_form13f.zip`, 1,738,805,156 bytes in total, all Last-Modified 2024-03-12 (an SEC regeneration).
- **Pins.** For each zip, `resources.tsv` pins the Content-Length, Last-Modified, sha256, INFOTABLE.tsv CRC-32 and the uncompressed size (151–265 MB each, 7.18 GB in total, streamed rather than extracted).
- **Rights.** US federal government work. The sec.gov privacy page, under "Website Dissemination", says: "Information presented on sec.gov is considered public information and may be copied or further distributed by users of the web site without the SEC's permission. Please consider appropriate citation to the SEC as the source." `download.sh` re-checks this text on every run. This is the same basis as the accepted SEC 13F VALUE, FTD, MIDAS, Form D and N-PORT recipes.

## Shape and conversion

- **Sample boundary.** One sample is one published quarterly data set (SEC's release unit), with rows in stored INFOTABLE order: grouped by accession, positions in filing order. Using one sample per filing would give mostly sub-1,000-row tables. This is the same boundary as the accepted SEC data-set recipes.
- **Parsing.** INFOTABLE.tsv is streamed from the zip and split on `\n` and tab only. The exact 15-column header is required, and columns are still looked up by name.
- **Filtering.** Only `SSHPRNAMTTYPE == 'SH'` rows are kept. `SSHPRNAMT` must match `^[0-9]+$` and be below 2^32. Values are stored unchanged as little-endian uint32.
- **Exclusions.** PRN rows are bond principal, a different unit; they are excluded and counted.
- **Missing values.** Nothing is rounded, clamped or imputed. If more than 0.01% of a file's SH rows are rejected, or more than 0.05% of its rows have the wrong field count, the build fails.
- **Kept as published.** Amendments (`13F-HR/A`) and the few rows tied to 13F-NT submissions are kept as published and quantified per sample in `samples.jsonl`, as in the i64 recipe.

## Accepted output

| Quantity | Value |
|---|---|
| Samples | 36 (2014q1..2022q4) |
| Primary values | 72,284,194 |
| Primary bytes | 289,136,776 |
| Sample size | 1,567,719 (2014q1) to 2,664,180 (2022q1) values; median 1,915,639 |
| SH rows | 72,284,222; dropped 28, all ≥ 2^32 filer errors (max 5 per file) |
| Other rejects | 0 missing, negative, decimal, scientific or malformed; 0 field-count rejects |
| PRN rows excluded | 606,860; other type tokens 0 |
| Zeros kept | 600,228 (0.83%) |
| Above 65,535 | 19,412,262 (26.9%; 23.8–31.5% per file) |
| At or above 2^24 | 146,887 |
| At or above 2^31 (kept) | 36 |
| Per-file medians | 10,000 to 19,652 shares |
| Distinct values per file | 361k to 451k |
| Amendment rows | 5,193,099 (7.2%; 2.9–14.9% per file) |
| Strict v2 | STRONG: nearest `ec_eutl_unit_transfer_amount_u32` at fdist 0.286 (d_bf 24.8%, c_top3 27.4%); best_bf 1.74, top op `zl.field_lz`, gap_pct -10.3% |

## Judge checks

- **Gate.** `gate.py` passes with no warnings.
- **verify.sh.** I ran it myself: exit 0, `VERIFY OK samples=36 values=72284194 bytes=289136776`.
- **Local-only build.** `build.sh`, `verify.sh` and `scripts/form13f_shares.py` make no network calls and contain no credentials.
- **Pins.** All 36 `resources.tsv` sha256 values equal the downloaded `SHA256SUMS`.
- **Separate decode.** I decoded the 2020q4 zip with my own `csv.reader` script. It gives 2,137,974 SH values, list-equal to the stored `2020q4.bin`.
- **Large values.** The values ≥ 2^31 in 2020q4 are Sprint Corporation positions of about 3.08B shares. Put/Call option rows (~10%) still report share counts.
- **Distributions.** I checked 4 samples with `struct`/`array`. They show heavy-tailed share counts:
  - p50 11k–20k, p99 4.3M–5.6M, max about 1.2B;
  - round-lot spikes, with 13–23% of values multiples of 100;
  - no single value above 1.2%;
  - about 25% of values above 65,535, so 32 bits is honest.
- **Cross-quarter redundancy.** It is small: zstd `--long` on 2018q1+q2 gives 8.91 MB, against 9.14 MB compressed separately (~2.6%).
- **License.** I read the Website Dissemination text in the downloaded policy page myself.
- **Novelty.** `novelty.py --terms` finds only the i64 13F VALUE recipe and its downstream monitor entry. The `--type`, `--instrument` and `--archive` lookups return 0. `novelty.py --url` crashes on an unrelated malformed recipe URL (tool bug), so I grepped the recipes by host path instead; only the i64 recipe uses that path, and its files do not overlap with this recipe's.
