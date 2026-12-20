# US Census Bureau County Business Patterns (US Government Work), NAICS Era 1998-2023: County x NAICS-Hierarchy Annual Payroll (ap, $1,000) in Published Row Order (state, county, sector -> 6-digit industry), One Reference-Year County File per Sample, UInt32

- Candidate id: `census_cbp_county_naics_annual_payroll_kusd_u32`
- Width: uint32
- Quantity: Annual first-quarter-employer payroll in thousands of US dollars for each county x NAICS code row. The NAICS code runs from the all-sector total ('------') down through 2-, 3-, 4-, 5- and 6-digit levels, so equal values repeat down the hierarchy when one industry dominates (probe: 1325 / 1213 / 1213 / 1213 / 1213).
- Source: https://www.census.gov/programs-surveys/cbp.html
- Resources: https://www2.census.gov/programs-surveys/cbp/datasets/, https://www2.census.gov/programs-surveys/cbp/datasets/2021/cbp21co.zip, https://www2.census.gov/programs-surveys/cbp/datasets/2023/cbp23co.zip, https://www2.census.gov/programs-surveys/cbp/datasets/1998/cbp98co.zip
- License: US Government Work (public domain, 17 U.S.C. 105)
- License evidence: https://www.law.cornell.edu/uscode/text/17/105
- License quote: Copyright protection under this title is not available for any work of the United States Government. (CBP is produced by U.S. Census Bureau employees; local precedent: census_acs_pums recipes use 'U.S. Government Work', https://www.usa.gov/government-works.)
- Natural record: One reference-year county file cbpYYco.zip holding a single cbpYYco.txt CSV, about 1.1-1.4 M rows. One sample is the 'ap' column in published row order.
- Estimated samples: 26
- Estimated primary values: 32,000,000
- Estimated download bytes: 390,000,000
- Estimated primary bytes: 128,000,000
- Decode path: curl the zips (12.9-16.4 MB each). Python stdlib zipfile (deflate) + csv, with columns found by case-insensitive header name: headers changed over the years (1998-era uppercase, empflag/ap_nf flags). Emit int(ap) as '<I'. Before about 2017, suppressed cells are ap=0 with a 'D' flag: either keep them as published zeros or drop them with a count, and record the choice in the manifest. Validate that the US-total-free county rows are integers >= 0.
- Novelty kind: new_source
- Measurement type: administrative_wage_totals
- Instrument line: US Census Bureau County Business Patterns (Business Register establishment universe), NAICS county files
- Archive collection: census_www2_cbp_datasets
- Novelty evidence: `novelty.py --terms county business patterns payroll`: no CBP recipe, registry, ledger or downstream entry; www2.census.gov/programs-surveys/cbp appears in no manifest. `--type administrative_wage_totals --archive census_cbp`: the only member is bls_qcew_county_quarterly_wages_i64 at 64-bit (whole-USD quarterly wages, a different agency and source). There is no 32-bit family of this type. `novelty.py --url` crashes on a malformed URL in the corpus (Invalid IPv6 URL), so a manual grep stood in for it.
- Homogeneity: One quantity ($1,000 annual payroll), one unit and one producer program across the NAICS era (1998-2023). Restrict to the NAICS era: the 1986-1997 SIC-coded files have a different hierarchy and layout. Noise infusion (G/H/J flags, from 2007) perturbs values but keeps the same integer lattice. Do not bundle emp, qp1 or the establishment-size counts, which are other quantities.
- Risks: Width honesty: the AL-2021 probe gave median 2,560 and p90 29,529, with only ~4.8% of values above 65,535 (max 19.6 M). The upper bytes are used, but rarely, so a judge could call it thin 32-bit. Larger states will raise the share. The pre-2017 suppressed zeros are a policy choice. Strict v2 may pair it with other heavy-tailed u32 economic counts (HMLR prices, FGIS lot weights, HPMS AADT); the hierarchical exact-repeat runs are the distinguishing structure. Header and format drift across 26 years needs per-year column mapping.
- Probe evidence: 2026-12-20: the www2.census.gov/programs-surveys/cbp/datasets/ listing has years 1986-2023. HEAD (all HTTP/2 200): cbp98co.zip 15,824,350 B; cbp03co 14,924,287; cbp08co 16,430,296; cbp13co 15,098,248; cbp18co 13,460,475; cbp21co 11,545,498; cbp23co 12,919,520. A 200 KB range GET of cbp21co.zip inflates (method 8) to 19,330 rows with header 'fipstate,fipscty,naics,emp_nf,emp,qp1_nf,qp1,ap_nf,ap,est,n<5,...'. ap: min 19, p10 343, median 2,560, p90 29,529, max 19,614,808; flags G 8760 / H 6597 / J 3973. cbp23co.zip has the same header.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_32bit/scout.20261220_051013_596853.jsonl`).
