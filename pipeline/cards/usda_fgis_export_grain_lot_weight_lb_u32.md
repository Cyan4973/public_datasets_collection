# USDA AMS Federal Grain Inspection Service (FGIS) Export Grain Inspection Records, CY1983-CY2026 (US Federal Public Domain): Per-Inspected-Lot Official Export Weight in Whole Pounds (Pounds column) for Vessel, Barge, Rail, Truck and Container Lots, One Calendar-Year File per Sample, UInt32

- Candidate id: `usda_fgis_export_grain_lot_weight_lb_u32`
- Width: uint32
- Quantity: Officially inspected/weighed export grain lot weight in pounds, one value per inspection certificate (row), in file order. Ranges from about 44,000 lb (truck/container lots) to about 1.9e8 lb (ocean vessels). In CY2023, 95% of values exceed 65535 and 16% exceed 2^24. The distribution is low-cardinality and heavy-runs: 2,922 distinct values among 22,859 lots, standard container lot sizes repeat (1,080,000 lb x 3,896), and about 90% are multiples of 100.
- Source: https://fgisonline.ams.usda.gov/ExportGrainReport/
- Resources: https://fgisonline.ams.usda.gov/ExportGrainReport/CY2023.csv, https://fgisonline.ams.usda.gov/ExportGrainReport/CY1983.csv, https://fgisonline.ams.usda.gov/ExportGrainReport/CY2026.csv, https://www.ams.usda.gov/resources/fgis-data-and-statistics
- License: US Government work, public domain (17 U.S.C. 105)
- License evidence: https://www.ams.usda.gov/resources/fgis-data-and-statistics
- License quote: FGIS (USDA Agricultural Marketing Service) publishes 'Federal Grain Inspection Services Yearly Export Grain Totals ... Export Grain Inspection 2026 ... 1983' as open downloads on its official statistics page. These are works of a US federal agency, which 17 U.S.C. 105 places in the public domain. No separate license page states this explicitly; the rights rest on 17 U.S.C. 105, as for the accepted BOEM/FHWA recipes.
- Natural record: One calendar-year export inspection file (CYyyyy.csv, one row per inspected lot/certificate). The sample is that year's Pounds column in file order (about 15k-30k lots per year).
- Estimated samples: 44
- Estimated primary values: 900,000
- Estimated download bytes: 350,000,000
- Estimated primary bytes: 3,600,000
- Decode path: curl each CYyyyy.csv (5-12 MB each; the server ignores Range, so the files are fetched whole, which is fine). Pure-stdlib csv.reader with errors='replace'. Locate the 'Pounds' header column, require every non-empty value to be a pure digit string and to fit uint32, record blanks per the missing-value policy, and pack little-endian uint32. Verify that '1000 Bushels' and 'Metric Ton' are derived from Pounds, keep them out, and do not emit them.
- Novelty kind: new_source
- Measurement type: commodity_shipment_lot_weight
- Instrument line: FGIS official export inspection and weighing (certified hopper/belt scales at export elevators, plus container/truck lot weighing)
- Archive collection: usda_ams_fgis_export_grain_reports
- Novelty evidence: novelty.py --url fgisonline.ams.usda.gov/ExportGrainReport/CY2023.csv --terms 'export grain' 'grain inspection' FGIS: no URL, recipe, registry, ledger or downstream matches. --type commodity_shipment_lot_weight --archive usda_ams_fgis: 0/0. Only agriculture families nearby are rasters (CDL confidence u8, gNATSGO, GLW4) and none are per-lot trade weights.
- Homogeneity: One quantity, unit and process: the official FGIS export weight per certificate in whole pounds. Carrier types (ship/barge/rail/truck/container) give a genuinely multi-modal distribution but share unit and lattice. The builder should check that the column semantics hold across the 1983-2026 schema (header names are stable in the probed 2023 file) and drop any year whose Pounds field is blank or rescaled.
- Risks: (1) Volume is modest: about 3.6 MB primary from about 350 MB of wide CSVs (roughly a 1% extraction ratio). This is per-record column extraction, not an aggregate, but a screener may cite the thin-signal rule. No leaner source exists. (2) Rights rest on 17 U.S.C. 105; there is no explicit license sentence on fgisonline. (3) Low entropy (repeated standard lot sizes) could make it highly compressible, which is good for regime novelty but means small absolute bytes. (4) Older years may have different carrier mixes or rounding, so check per-year statistics. (5) The 2026 file is still being updated, so pin a size/sha256 or exclude the current year.
- Probe evidence: 2026-12-20: FGIS listing page live with CY1983..CY2026 links. HEAD gave content lengths CY1983 5,450,608; CY1990 3,810,231; CY2000 5,039,245; CY2010 9,798,830; CY2023 10,509,697; CY2025 11,781,707; CY2026 11,838,873. The CY2023 file was fetched whole (a Range request was ignored, 10.5 MB). It has 22,859 rows and a 'Pounds' column that parses as integers for every row (0 bad), min 44,000, max 189,113,140, 2,922 distinct values. Top values: 1,080,000 x3896, 594,000 x1127, 54,000 x1060.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_32bit/scout.20261220_025947_387261.jsonl`).
