# FEC Operating Expenditures disbursement amount int64 development

## Outcome

Accepted `fec_oppexp_committee_disbursement_amount_cents_i64`, the int64 retry of the rejected `fec_oppexp_committee_disbursement_amount_cents_i32` attempt. It follows that record's retry condition: exact signed int64 cents, all 11 closed cycles 2004–2024, the 2004–2020 files pinned, ETags captured at download time for the weekly-regenerated 2022/2024 files, memo and amendment rows kept as published, and a 64-bit Strict v2 check against the existing int64 money families.

This is the first campaign-finance source in the corpus. Each value is one itemized Schedule B operating-expenditure disbursement (payroll, rent, consulting, media buys, card fees, refunds) filed by a federal candidate committee, PAC or party committee.

## Source and rights

- Source: FEC bulk data, `https://www.fec.gov/files/bulk-downloads/<YYYY>/oppexp<YY>.zip` (302 redirect to the FEC's public S3 bucket). The schema is on the Operating Expenditures file-description page. The header is `oppexp_header_file.csv`, and its 25 columns are pinned.
- Download: 11 zips, 520,474,070 bytes. Each zip holds one `oppexp.txt` member, about 3.36 GB uncompressed in total, streamed and never extracted.
- Pins: 2004–2020 by Content-Length, S3 multipart ETag (recomputed from the bytes: 15 MiB parts for 2004–2014, 8 MiB for 2016–2020), s3cmd md5 (2004–2014), and member CRC-32 and size. 2022 (`bb2500c1bf6b8eb7803e266e66db4044-8`) and 2024 (`21018b930b6d1cfea3c161551f233e3c-9`) are live objects. Their served ETags were captured and recomputed from the bytes, and they are recorded in the provenance records and the index.
- License: US Government work, not subject to copyright (17 U.S.C. 105). FECA requires the FEC to publish these reports. The FEC's sale-or-use page says the restriction "applies only to the use of individual contributor information". The recipe emits only numeric amounts, with no names, addresses or IDs.

## Shape and conversion

- Natural record: one two-year cycle `oppexp.txt` file. Rows interleave filings (2024: 254,759 FILE_NUM runs for 57,296 filings), so the cycle file is the publisher's unit, not a concatenation the recipe made. No files exist before 2004 (HTTP 404 for 2000 and 2002). 2026 is the open cycle and is excluded.
- Each line is split on `b'|'` and must have 26 fields with an empty trailing field. Field 13 (`TRANSACTION_AMT`, NUMBER(14,2)) is converted as `Decimal(tok) * 100` with an integrality assert, and any sub-cent digit or non-decimal token is fatal. Values are stored as little-endian int64, rows in published order.
- Missing-value policy: an empty amount is dropped and counted (fatal above 1% per cycle), as is a malformed line (fatal above 0.01%). Zeros and negatives are kept.
- Memo rows (`MEMO_CD='X'`, 155k–786k per cycle) and amended/termination rows are kept as published, the same way in every cycle.
- Width: 74 values exceed the int32 range (|v| ≥ 2^31 cents) across 7 of the 11 cycles, and negatives rule out unsigned storage, so int64 is the narrowest native integer width.

## Accepted output

- Samples: 11 (one per cycle 2004, 2006, …, 2024)
- Primary values: 18,112,563
- Primary bytes: 144,900,504
- Minimum sample: 954,704 values (2004)
- Median sample: 1,655,964 values (2012)
- Maximum sample: 2,310,524 values (2020)
- Empty amounts dropped: 267 (2004–2012 only, at most 125 per cycle). Malformed lines: 0. Blank lines: 0.
- Range: −1,602,452,612 .. 11,998,001,000 cents. Negatives 6,750–25,530 per cycle.
- Distinct values per cycle: 191,370–368,244. The most common value fills at most 1.53% of a cycle.
- Aggregate SHA-256 of the samples concatenated in cycle order: `f2565a61ac9bbbc764b9ea7d439f3029edb96775a25c1ba9d56d8aa445b4864b`
- Strict v2: STRONG. Nearest family `cremona_ecdata_elliptic_curve_weierstrass_coeff_i64:a4_i64` at fdist 0.520 (d_bf 0.30, c_top3 0.41), best_bf 4.01 (`zl.sparse_num`), gap −2.42%. No clones among the int64 money families.

Drift caveat: re-downloading after the FEC regenerates 2022/2024 changes those two samples, and verify then fails on the manifest total until the manifest is refreshed. 2004–2020 are fixed by their pins, and a re-publication of one of them fails loudly in download.sh.

## Judge checks

- `gate.py staging/fec_oppexp_committee_disbursement_amount_cents_i64`: PASS, no warnings.
- `bash verify.sh` (run by the judge): exit 0 in 57 s. The independent parser (own ZIP and inflate code, non-Decimal cents) reproduced all 11 samples byte for byte and matched every index field and the manifest totals.
- `build.sh` reads only local zips, `resources.tsv` and the provenance records. In the download log every cycle passed ETag/md5/CRC validation.
- Bytes, decoded with `struct '<q'` on 5 cycles: log10|cents| mostly 3–5. Whole-dollar share 28–41%. Common cent endings .50/.95/.99/.90. Adjacent-equal share 7–8%. Upper 32 bits are only sign extension except for the 74 genuine values above the int32 range.
- My own float-free parse of the first 400k raw rows of 2006, 2014 and 2020 matched the stored samples with 0 mismatches. Only Schedule B rows appear (lines 17/21B/23).
- Amendment duplication: 0.25% repeated (cmte, TRAN_ID, amount) keys, and only 173 of 50,295 reports have more than one FILE_NUM. The bulk file keeps the latest report versions, so the stream is not padded with duplicates.
- Rights: I re-read the description page (the taxpayer-expense footer and the TRANSACTION_AMT NUMBER (14,2) schema) and fetched the FEC sale-or-use page. The restriction is limited to individual contributor information. No credentials appear in any script.
- Novelty: `novelty.py --terms` and a manifest grep for fec.gov found no local or downstream FEC family. `--type`, `--instrument` and `--archive` each return 0. `novelty.py --url` crashes on an unrelated recipe's URL (a tooling bug), so I used the grep instead.
- Scope: a HEAD probe shows 2000 and 2002 return 404 and 2026 is live (the open cycle), so 11 is the full closed-cycle population.
