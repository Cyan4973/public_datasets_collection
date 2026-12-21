# EU Emissions Trading System, European Union Transaction Log (EUTL Public, European Commission DG CLIMA; Commission reuse policy CC BY 4.0): Per-Transaction-Line Transferred Unit Amount (AMOUNT, whole allowances/credits = tCO2e) for All Non-ESD Registry Transactions, Published Row Order, One Transaction-Date Year per Sample (2005-2026), UInt32

- Candidate id: `ec_eutl_unit_transfer_amount_u32`
- Width: uint32
- Quantity: AMOUNT column of transactions_EUTL_PUBLIC_NOTESD_<date>.csv: the number of EU ETS units (EUA, EUAA, CER, ERU, AAU, ...) moved by each transaction line, in whole units (1 unit = 1 tCO2e). This is an exact non-negative integer. Lines split one transaction by originating registry, unit type, period, project and track, and each line carries its own genuine amount.
- Source: https://union-registry-data.ec.europa.eu/report/welcome
- Resources: https://union-registry-data.ec.europa.eu/api/data-download, https://climate.ec.europa.eu/document/download/6be60240-c5ec-4389-a78a-b5a16d6b9849_en?filename=transactions_eutl_2026.zip
- License: CC BY 4.0 (European Commission reuse policy, Commission Decision 2011/833/EU)
- License evidence: https://commission.europa.eu/legal-notice_en
- License quote: Unless otherwise indicated (e.g. in individual copyright notices), content owned by the EU on this website is licensed under the Creative Commons Attribution 4.0 International (CC BY 4.0) licence. This means that reuse is allowed, provided appropriate credit is given and changes are indicated.
- Natural record: One transaction line of the EUTL public transaction log. The only bulk object is one table, which the sample design partitions by TRANSACTION_DATE year (one year of registry activity per sample), as accepted single-table registry recipes do (MSHA, CBP, FDIC SOD).
- Estimated samples: 21
- Estimated primary values: 2,210,346
- Estimated download bytes: 41,525,361
- Estimated primary bytes: 8,841,384
- Decode path: Read the current zip URL from the api/data-download JSON (key 'Transactions'; it changes with each extract), then curl it, pinning size and sha256. Members use method 14 (LZMA), which stdlib zipfile reads through lzma; verified by decoding raw LZMA1 from a range GET. Stream the 1.53 GB member transactions_EUTL_PUBLIC_NOTESD_*.csv with the csv module (UTF-8, quoted, 66 columns). Take AMOUNT (the last column) and the TRANSACTION_DATE year, check each amount is an integer in 0..2^32-1, and write little-endian uint32 per year. Exclude the ESD member.
- Novelty kind: new_modality
- Measurement type: emission_allowance_transfer_quantity
- Instrument line: EU ETS Union Registry / European Union Transaction Log (EUTL Public)
- Archive collection: eu_union_registry_eutl
- Novelty evidence: novelty.py (wrapper) finds no URL match for union-registry-data.ec.europa.eu or climate.ec.europa.eu, and the terms EUTL and allowance hit no registry, ledger or downstream family. --type emission_allowance_transfer_quantity and --archive eu_union_registry_eutl both have 0 members. Nothing in the vocabulary covers carbon-market registry transfers. This is a transaction ledger, not published totals: issuance and allocation lines run to hundreds of millions, trades and surrenders range from 1 to millions, and round lots (1,000, 5,000, 10,000, 100,000) recur heavily.
- Homogeneity: One quantity (units moved per line), one unit (1 tCO2e-equivalent unit), one registry system, one file. EUA and international-credit lines share unit semantics and transaction mechanics. The builder may restrict to EUA/EUAA lines if the judge sees regime mixing. ESD AEA lines are in a separate member and excluded.
- Risks: (1) u32 range: issuance or allocation lines could exceed 4.29e9. Unlikely given the annual cap of about 2.1 billion, but the builder must verify the maximum. (2) The zip URL is extract-dated (20261006) and changes, so discover it from /api/data-download and pin it. (3) The file contains account-holder names and addresses; only AMOUNT and the year are used. (4) Rows are not date-sorted, so keep published order within each year. (5) Strict v2 could still match a heavy-tailed economic u32 family (CBP, FDIC, RMA); the round-lot motifs are the counter-argument. (6) climate.ec.europa.eu pages render empty to curl, so the rights evidence is the europa.eu-wide Commission legal notice.
- Probe evidence: /api/data-download returned the JSON list. A range GET of the transactions zip returned HTTP 206 'bytes 0-1023/41525361'. The tail central directory lists README.txt, the ESD csv (739,157 B) and the NOTESD csv (1,528,479,625 B uncompressed, 41,501,577 compressed, method 14). The README, decoded with stdlib lzma, says the NOTESD file 'holds 2,210,346 lines ... for 1,368,126 distinct transactions'. The header ends in TRACK, EXPIRY_DATE, AMOUNT. Sample AMOUNT values: 6193, 5662, 56, 11917, 20599, 161955, 228263, 7000. Dates such as 2015-11-04.

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_32bit/scout.20261221_080718_489507.jsonl`).
