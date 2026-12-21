# USDA Risk Management Agency (RMA) Federal Crop Insurance Summary of Business, State/County/Crop with Coverage Level (sobcov, US Government Work, Public Domain), Commodity Years 1989-2025: Per County x Crop x Insurance Plan x Coverage Category x Delivery Type x Coverage Level Liability Amount (whole USD), Published Row Order, One Commodity-Year File per Sample, UInt32 (optional second series: signed Indemnity Amount, Int32)

- Candidate id: `usda_rma_sobcov_county_crop_coverage_liability_usd_u32`
- Width: uint32
- Quantity: Liability Amount ($, layout element 21), 'The maximum dollar amount of insurance for this crop unit line item', in whole dollars. It is heavy-tailed: 0 (32% of rows) up to hundreds of millions (236 M in the first 9k rows of 2023), with more than half of the non-zero values above 65535. Optional sibling: Indemnity Amount ($, element 27, signed S9(15)), which is 63% zeros, as Int32.
- Source: https://www.rma.usda.gov/tools-reports/summary-of-business/state-county-crop-summary-business
- Resources: https://pubfs-rma.fpac.usda.gov/pub/Web_Data_Files/Summary_of_Business/state_county_crop/sobcov_2023.zip, https://pubfs-rma.fpac.usda.gov/pub/Web_Data_Files/Summary_of_Business/state_county_crop/sobcov_1989.zip, https://pubfs-rma.fpac.usda.gov/pub/Web_Data_Files/Summary_of_Business/state_county_crop/, https://pubfs-rma.fpac.usda.gov/pub/Web_Data_Files/Summary_of_Business/state_county_crop/SOB_State_County_Crop_with_Coverage_Level_1989_Forward.pdf
- License: US Government work, public domain (17 U.S.C. 105); open anonymous USDA RMA downloads
- License evidence: https://www.rma.usda.gov/tools-reports/summary-of-business/state-county-crop-summary-business
- License quote: The page is 'An official website of the United States government ... A .gov website belongs to an official government organization in the United States.' The layout PDF states: 'The crop insurance experience file contains Summary of Business data summarized to the State/County/Crop level and includes the Coverage Level for commodity years from 1989 forward.' There is no separate license sentence; the rights basis is the statute, as for the accepted usda_fgis_export_grain_lot_weight_lb_u32.
- Natural record: One commodity-year sobcov_YYYY.zip holding one pipe-delimited sobcov_YYYY.txt, with 28 fields per row and an identical layout for 1989-2025. Emit field 21 (index 20) for every row in published order. Exclude the in-progress crop years 2026 and 2027.
- Estimated samples: 37
- Estimated primary values: 4,000,000
- Estimated download bytes: 90,000,000
- Estimated primary bytes: 16,000,000
- Decode path: curl -C - each sobcov_YYYY.zip (0.84-3.4 MB). Decode with stdlib zipfile, read latin-1 lines with CRLF stripped, split on '|', and assert 28 fields. Read liability with int(f[20].strip()) and indemnity with int(f[26].strip()), which is signed. Assert ranges, then write array('I') and array('i') little-endian.
- Novelty kind: new_source
- Measurement type: crop_insurance_liability
- Instrument line: federal_crop_insurance_program_administrative_records
- Archive collection: usda_rma_summary_of_business
- Novelty evidence: novelty.py --terms 'rma summary business', 'crop insurance' and sobcov, and --url https://pubfs-rma.fpac.usda.gov/..., return no matches anywhere. --type crop_insurance_liability --archive usda_rma_summary_of_business gives 0/0. There is no crop-insurance type in the vocabulary. The closest admin-dollar families are census_cbp_county_naics_annual_payroll_kusd_u32, fdic_sod_branch_deposits_kusd_u32 and usgs_pnsp_epest_county_pesticide_use_high_hg_u32. No rma, sobcov or pubfs-rma hits in the registry or ledger.
- Homogeneity: One quantity (insured liability, USD) across 37 years and one layout. Indemnity, if kept, is a distinct quantity (signed, zero-inflated), not a symmetric sibling; drop it if it is flagged as redundant.
- Risks: Main risk: a Strict v2 collision with the existing heavy-tailed admin-dollar u32 families (CBP payroll, FDIC deposits). The differences are the 32% exact zeros, coverage-level ladders creating runs of related magnitudes, and whole-dollar units. Volume is modest (about 16 MB per series). Indemnity is signed and must be i32. Rights rest on statute. Exclude crop years 2026 and 2027. A finer sobtpu_YYYY (1999-) variant with about 2.5x more rows exists if more volume is needed.
- Probe evidence: 2026-12-20: The landing page lists sobcov_1989..2027.zip. Content-length HEADs: 1989 841,114; 1995 1,348,941; 2000 2,062,946; 2005 2,320,853; 2015 2,892,668; 2020 2,758,685; 2023 3,157,326; 2026 3,384,543. Range-GET 0-200000 of the 2023 zip gave 9,228 rows of 28 fields; liability 32.2% zero, max 235,810,072, 4,866 > 65535; indemnity 63.0% zero, max 39,816,655. The 1989 and 2010 files have the same 28-field layout. The layout PDF (dated 5/28/2026) defines element 21 'Liability Amount ($) 9(15)' and element 27 'Indemnity Amount ($) S9(15)'.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_32bit/scout.20261220_225158_337471.jsonl`).
