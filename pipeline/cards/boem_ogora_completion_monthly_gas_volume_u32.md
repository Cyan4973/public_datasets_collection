# BOEM Gulf of America OCS OGOR-A Well-Completion Production Records (US Federal Public Domain): Operator-Reported Monthly Gas Production Volume per Producing Completion (MON_G_PROD_VOL, mcf), Integer, One Production Year per Sample, UInt32

- Candidate id: `boem_ogora_completion_monthly_gas_volume_u32`
- Width: uint32
- Quantity: Monthly gas volume in mcf produced by each producing offshore well completion, as reported by the operator on the Oil and Gas Operations Report Part A. These are native 9-digit integers. Only rows with DAYS_ON_PROD > 0 (producing completion-months) are primary. Median is about 2.2k mcf; the heavy tail reaches about 1.9M mcf per month, and about 7% of values exceed 65535.
- Source: https://www.data.boem.gov/Main/OGOR-A.aspx
- Resources: https://www.data.boem.gov/Production/Files/ogora2010delimit.zip, https://www.data.boem.gov/Production/Files/ogora2025delimit.zip, https://www.data.boem.gov/Production/Files/ogora1996delimit.zip, https://www.data.boem.gov/Production/Files/ogora1990-1995delimit.zip, https://www.data.boem.gov/Production/Files/ogora1980-1989delimit.zip, https://www.data.boem.gov/Production/Files/ogora1947-1979delimit.zip, https://www.data.boem.gov/Main/HtmlPage.aspx?page=ogora
- License: US Government work / public domain (17 U.S.C. 105)
- License evidence: https://www.boem.gov/copyright
- License quote: Generally, materials produced by federal agencies are in the public domain and may be reproduced without permission.
- Natural record: One production calendar year of OGOR-A completion records, as published: yearly files from 1996 to 2025. The decade files 1947-1979, 1980-1989 and 1990-1995 are split by the PRODUCTION_DATE year. Keep only years with at least 1,000 producing records.
- Estimated samples: 60
- Estimated primary values: 2,500,000
- Estimated download bytes: 185,000,000
- Estimated primary bytes: 10,000,000
- Decode path: curl the pinned delimited zips (size and Last-Modified from HEAD). Each holds one stored or deflated .txt member, which stdlib zipfile reads. Parse with stdlib csv: comma-separated, quoted, no header, 19 fields. Field 3 is PRODUCTION_DATE (YYYYMM), field 4 DAYS_ON_PROD, field 5 PRODUCT_CODE, fields 6/7/8 the oil/gas/water monthly volumes as 9-digit zero-padded integers. Keep rows with DAYS_ON_PROD in 1..31 and write the gas volume as uint32 LE in file order. Optional second primary series: the oil volume MON_O_PROD_VOL (bbl), u32. Auxiliary: days on production (u8). Reject a file if the field count is wrong, a volume is non-numeric, or a year is mixed in a yearly file.
- Novelty kind: new_modality
- Measurement type: hydrocarbon_production_volume
- Instrument line: boem_ogor_a_operator_report
- Archive collection: data.boem.gov
- Novelty evidence: No local, registry or ledger hit: grep for boem/ogor in datasets/, staging/, attempts/dataset_status.tsv and pipeline/candidates.tsv gives 0. novelty.py --terms OGOR boem gives no matches in recipes, registry, ledger or downstream. novelty.py --type hydrocarbon_production_volume --archive data.boem.gov gives 0 and 0. The vocabulary has no measurement type for oil and gas production volumes; the closest are financial and price series and the EIA petroleum prices (f64).
- Homogeneity: One quantity (gas mcf per completion-month), one reporting process (the OGOR-A form), one unit and integer lattice, one region (Gulf of America OCS). Oil and water are different quantities and are not bundled into the gas series. Non-producing (DAYS_ON_PROD=0) rows are about 77% of records and are left out of the primary series so that zero fill does not dominate.
- Risks: (1) Byte novelty: heavy-tailed u32 integer volumes in lease/completion order could look like other heavy-tailed u32 count or price families (HM Land Registry prices, SEC MIDAS counts, Azure blob sizes) under Strict v2. This is the main risk. (2) Moderate absolute volume: about 2-3M values (about 10 MB per series) from about 185 MB of zipped text. That clears the floor easily but is thin relative to the download. (3) The decade files need splitting by year. (4) Range GETs on data.boem.gov answered 416 for one file, so download whole files; they are small. (5) Operator re-reporting changes yearly files (Last-Modified Dec 2026), so pin sizes.
- Probe evidence: HEAD ogora2010delimit.zip: 200, 3,714,310 B. 2024: 1,400,354 B. 2025: 1,321,720 B. 1996: 4,748,555 B. 1947-1979: 29,212,110 B. 1980-1989: 39,026,758 B. 1990-1995: 27,152,211 B. A 64 KB range of the 2010 zip held member ogora2010delimit.txt (deflate, 28,853,797 B uncompressed). Inflating the first 3,239 rows showed 19-field quoted CSV, for example '" 00016"," E019","201001","29","O","000000163","000018846","000000905",...'. 733 of those rows are producing. Among producing rows: gas zero fraction 2.3%, max 1,878,927, 6.8% > 65535, median non-zero 2,208. Oil zero fraction 14.7%. The field-definition page (HtmlPage.aspx?page=ogora) gives MON_O/G/WTR_PROD_VOL as 9-character fields and DAYS_ON_PROD as 2 characters.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_32bit/scout.20261216_095235_117000.jsonl`).
