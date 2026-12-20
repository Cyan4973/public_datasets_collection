# FDIC Summary of Deposits (Branch Office Deposits API, US Public Domain): Per-Branch Total Deposits as of June 30 (DEPSUMBR, $1,000) for Every FDIC-Insured Institution Branch, One Survey Year per Sample (1994-2026), UInt32

- Candidate id: `fdic_sod_branch_deposits_kusd_u32`
- Width: uint32
- Quantity: DEPSUMBR, the deposits booked at each branch office in whole thousands of USD (heavy-tailed: 0 for non-deposit offices, up to 593,070,013 = $593B at a megabank main office). Sorted by (CERT, BRNUM).
- Source: https://api.fdic.gov/banks/docs/
- Resources: https://api.fdic.gov/banks/sod?filters=YEAR:2023&fields=CERT,BRNUM,DEPSUMBR&limit=10000&offset=0&format=csv&sort_by=CERT&sort_order=ASC, https://www.fdic.gov/data.json
- License: US Public Domain (usa.gov Public Domain label), stated in the FDIC DCAT catalog for the Branch Office Deposits API distribution
- License evidence: https://www.fdic.gov/data.json
- License quote: Branch Office Deposits API distribution: "license": "https://www.usa.gov/publicdomain/label/1.0/", "rights": ["This distribution is publicly accessible. It may be copied, published, distributed, transmitted, cited, and adapted consistent with the stated license."], "accessRights": "Public"
- Natural record: One annual Summary of Deposits survey (all branch offices as of June 30 of YEAR). Totals: 1994 81,297 rows; 2010 98,520; 2023 77,770; 2025 76,097; 2026 75,859.
- Estimated samples: 33
- Estimated primary values: 2,850,000
- Estimated download bytes: 100,000,000
- Estimated primary bytes: 11,400,000
- Decode path: curl pages the API's CSV output (limit=10000, offset paging works past 10,000: offset=95000 returned rows) per YEAR filter with fields CERT,BRNUM,DEPSUMBR. Python csv module, sort by (CERT, BRNUM), check that row count equals meta total, write DEPSUMBR as little-endian uint32. No container decoding is needed.
- Novelty kind: new_source
- Measurement type: bank_branch_deposits
- Instrument line: fdic_summary_of_deposits_annual_survey
- Archive collection: api.fdic.gov/banks
- Novelty evidence: novelty.py on api.fdic.gov/banks/sod with terms 'summary of deposits', fdic: no URL, recipe, registry, ledger or downstream matches. measurement_type bank_branch_deposits has no members. The nearest local relative is census_cbp_county_naics_annual_payroll_kusd_u32 (also $1,000 units), but that is payroll in a nested county x NAICS hierarchy, not a balance sheet per branch.
- Homogeneity: One quantity (branch deposits), one unit ($1,000), one survey design (June 30 annual SOD), one row order. In 2023, 43,012 of 77,770 values are >65535 (55%), so u32 is genuinely needed. 2,392 exact zeros mark non-deposit-taking offices, and each bank's main office carries far larger balances than its branches.
- Risks: Strict v2 may judge it close to the CBP payroll family (both are heavy-tailed $K integers in administrative row order). The API host moved (banks.data.fdic.gov 301 to api.fdic.gov/banks), so recipes should use the new host. Sort ties need local (CERT, BRNUM) ordering for determinism. 2026 is the latest survey; pin the year list.
- Probe evidence: GET api.fdic.gov/banks/sod?filters=YEAR:1993 gives total 0; YEAR:1994 81297; 2026 75859. DEPSUMBR desc top: 593070013 (CERT 628). Filter DEPSUMBR:[65536 TO *] for 2023 gives 43012. CSV with offset=95000 for 2010 returned rows. data.json entry 'Branch Office Deposits' license is the usa.gov public domain label.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_32bit/scout.20261220_122800_047771.jsonl`).
