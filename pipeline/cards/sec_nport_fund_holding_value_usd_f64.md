# SEC Form N-PORT Data Sets (DERA, 2019q4-2026q3): Registered-Fund Monthly Portfolio Holdings, Per-Holding Reported Value in US Dollars at Cent Precision (FUND_REPORTED_HOLDING.CURRENCY_VALUE), One Published Quarterly Data Set per Sample, Float64

- Candidate id: `sec_nport_fund_holding_value_usd_f64`
- Width: float64
- Quantity: CURRENCY_VALUE: the USD value of each portfolio position (equities, debt, derivatives, repos, short positions) that registered investment companies report on Form N-PORT Part C. It is decimal with cents, signed (shorts and derivatives are negative), and heavy-tailed from under $1 to about $7e9.
- Source: https://www.sec.gov/data-research/sec-markets-data/form-n-port-data-sets
- Resources: https://www.sec.gov/files/dera/data/form-n-port-data-sets/2026q3_nport.zip, https://www.sec.gov/files/dera/data/form-n-port-data-sets/2019q4_nport.zip, https://www.sec.gov/files/dera/data/form-n-port-data-sets/2022q2_nport.zip, https://www.sec.gov/files/dera/data/form-n-port-data-sets/2024q4_nport.zip
- License: US federal government work; SEC website public information (same basis as accepted sec_form13f_infotable_holding_value_usd_i64)
- License evidence: https://www.sec.gov/privacy
- License quote: Information presented on sec.gov is considered public information and may be copied or further distributed by users of the web site without the SEC's permission.
- Natural record: One published DERA N-PORT quarterly data set: the FUND_REPORTED_HOLDING.tsv member, millions of holdings in file order. This follows the accepted 13F precedent (natural_record_kind sec_form13f_published_data_set_infotable). An individual filing often has fewer than 1,000 holdings, so per-filing samples would fall below the floor.
- Estimated samples: 8
- Estimated primary values: 45,000,000
- Estimated download bytes: 2,400,000,000
- Estimated primary bytes: 360,000,000
- Decode path: Read the zip central directory with a tail range GET (the zips are not ZIP64; 2026q3 is 462 MB). Range-fetch only the FUND_REPORTED_HOLDING.tsv member (2026q3: offset 5,658,770, 293 MB deflated, 952 MB TSV) and stream-inflate it with zlib.decompressobj(-15). Split on tabs; column 11 (CURRENCY_VALUE) is decimal text, decoded with float() and written as little-endian f64. Blank values are skipped and counted.
- Novelty kind: new_source
- Measurement type: fund_portfolio_holding_value
- Instrument line: SEC Form N-PORT Part C schedule of portfolio investments (registered investment company monthly filings), DERA structured extract
- Archive collection: sec_dera_structured_data
- Novelty evidence: grep for nport and n-port in attempts/dataset_status.tsv and pipeline/candidates.tsv found nothing. The related SEC families are the Form 13F INFOTABLE value (i64 whole dollars, institutional managers, STRONG) and the Financial Statement Data Sets (i64 XBRL facts). N-PORT is a different form, covering mutual funds and ETFs with debt and derivatives, reported at cent precision with signed values and decoded to f64. The bytes therefore differ structurally from the integer 13F and FSD families.
- Homogeneity: One field and one unit (USD value of a holding), one form and one compiler (DERA). The decimal precision is mostly 2 decimals; in a 36,377-row probe, 3,155 values were integers, 3,810 had 1 decimal, 29,405 had 2, and 7 had 3-5. BALANCE (shares/principal) and PERCENTAGE (12-digit computed ratios) are excluded as different regimes. Use quarterly data sets spread from 2019q4 to 2026q3. Each quarter covers three report months.
- Risks: (1) Natural-record argument: the judge may prefer per-filing records. Most filings are below the 1,000-value median floor, so the case rests on the 13F precedent. (2) The download is large (about 293 MB compressed per quarter for the one member). Range-extract it, and use 6-8 quarters, not all 28. (3) SEC requires a descriptive User-Agent and rate-limits. (4) Strict v2 might find it close to other heavy-tailed decimal money f64 families (FERC EQR, CEPII BACI, NADAC); the signed values and the 1 to 1e10 magnitude span may separate it. (5) The judge should confirm that CURRENCY_VALUE is the USD valuation; the readme names it as value reported in USD, with EXCHANGE_RATE given for non-USD holdings.
- Probe evidence: HEAD on 2026q3_nport.zip returned content-length 462,371,568 (last-modified 2026-10-07). A 64 KB tail range parsed the central directory (no ZIP64), listing 32 members including FUND_REPORTED_HOLDING.tsv (method 8, 293,354,020 compressed / 952,005,715 bytes, offset 5,658,770). A 1.5 MB range from that offset raw-inflated to a header of ACCESSION_NUMBER, HOLDING_ID, ..., BALANCE, UNIT, ..., CURRENCY_CODE, CURRENCY_VALUE, EXCHANGE_RATE, PERCENTAGE, .... In 36,377 rows, CURRENCY_VALUE had 33,914 distinct values, 1,613 negatives and a max of 6,726,081,215.71. The landing page lists 28 quarterly zips, 2019q4 to 2026q3.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_64bit/scout.20261220_014146_745356.jsonl`).
