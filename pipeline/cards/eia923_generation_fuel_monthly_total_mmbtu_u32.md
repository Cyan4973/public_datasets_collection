# US EIA Form EIA-923 'Power Plant Operations Report' (US Government public domain), Page 1 Generation and Fuel Data: monthly total fuel consumed for all uses (Tot_MMBtu_January..December, integer MMBtu) per plant x prime mover x reported fuel type, combustible-fuel rows, published row order with 12 months per row, one data year (2008-2024 final releases) per sample, UInt32

- Candidate id: `eia923_generation_fuel_monthly_total_mmbtu_u32`
- Width: uint32
- Quantity: Monthly total heat content of fuel consumed (electricity plus useful thermal output) at each US power plant / prime mover / fuel combination, in whole MMBtu. Values run from 0 (idle months) to about 3e7 MMBtu, with 12 seasonally correlated monthly values per row and strong plant-size heavy tails.
- Source: https://www.eia.gov/electricity/data/eia923/
- Resources: https://www.eia.gov/electricity/data/eia923/archive/xls/f923_2022.zip, https://www.eia.gov/electricity/data/eia923/archive/xls/f923_2008.zip, https://www.eia.gov/electricity/data/eia923/archive/xls/f923_2024.zip
- License: US Government public domain (EIA copyright and reuse statement)
- License evidence: https://www.eia.gov/about/copyrights_reuse.php
- License quote: "U.S. government publications are in the public domain and are not subject to copyright protection. You may use and/or distribute any of our data, files, databases, reports, graphs, charts, and other information products that are on our website..."
- Natural record: One annual EIA-923 final data release (Schedules 2-5 workbook, Page 1 sheet), the published per-year file. Sample = the Tot_MMBtu Jan-Dec values of every combustible-fuel row of that year, flattened row-major in published order. Years 2008-2024 share the f923 layout. Pre-2008 f906920 files differ and are excluded.
- Estimated samples: 17
- Estimated primary values: 2,600,000
- Estimated download bytes: 330,000,000
- Estimated primary bytes: 10,400,000
- Decode path: Outer zip (zipfile) -> EIA923_Schedules_2_3_4_5_M_12_<year>_Final*.xlsx -> inner zip -> xl/worksheets/sheet1.xml (Page 1) plus xl/sharedStrings.xml. Stream with xml.etree.iterparse, locate the header row by cell text 'Tot_MMBtu\nJanuary'..'December' (header sits a few rows below the titles), read the 'Reported Fuel Type Code' column for the row filter, and pack integer values as '<I' with an integer-exactness check.
- Novelty kind: new_quantity
- Measurement type: power_plant_monthly_fuel_heat_input
- Instrument line: EIA-923 plant operations survey (monthly fuel consumption, MMBtu)
- Archive collection: eia_electricity_data
- Novelty evidence: novelty.py --terms eia-923 / 'heat input': no matches. No manifest references f923/eia923. --type power_plant_monthly_fuel_heat_input --archive eia_electricity_data: 0/0. Existing nearby families are different quantities and cadences: epa_campd_hourly_unit_gross_load_mw_u16 (CEMS hourly MW), ons_brazil hourly kW generation i32, eia930 hourly BA demand MW i32.
- Homogeneity: One column family (Tot_MMBtu, unit MMBtu), one form and process. Restrict to combustible/reported fuels (e.g. exclude SUN, WND, WAT, NUC, GEO, WH, MWH, OTH, whose MMBtu are EIA-imputed heat-rate equivalents) by a value-independent fuel-code rule. Do not mix in Quantity (physical units vary by fuel: tons, barrels, Mcf), Elec_MMBtu (a near-duplicate sibling) or Netgen (3-decimal MWh; overflows int32 kWh for the largest plants).
- Risks: Each annual zip is 12-23 MB (about 330 MB total for 17 years). Values were integers in the probed 2022 file, but older years may carry decimals; the builder must check integer exactness per year and drop or narrow years if not. Tot_MMBtu is EIA-compiled (reported quantity x heat content), not a raw meter reading. Annual 'Final' file names vary ('_Final', '_Final_Revision'), so discover them from the zip central directory. Heavy-tailed table-column regime: Strict v2 proximity to BOEM monthly gas volume u32 or MSHA tons is possible, though the 12-month row blocks and zero runs differ. Only 17 samples.
- Probe evidence: The EIA-923 page lists f923_2008..2024 archive zips. f923_2022.zip: Content-Length 22,871,857, central directory lists EIA923_Schedules_2_3_4_5_M_12_2022_Final_Revision.xlsx (19,200,643 B compressed). A 4 MB range plus partial inflate showed sheet1.xml (26.5 MB XML) rows with Tot_MMBtu months as integers (e.g. 59592, 51270, 55852 ...; 40650, 12646, 22005, ...), Netgen with 3 decimals (17465.467), and zero-filled months on idle rows. f923_2008.zip answers a 1-byte range GET with 206, 12,029,482 B.

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_32bit/scout.20261221_191900_011804.jsonl`).
