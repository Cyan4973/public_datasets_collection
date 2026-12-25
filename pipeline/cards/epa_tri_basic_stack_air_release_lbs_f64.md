# US EPA Toxics Release Inventory (TRI, EPCRA Section 313) Basic Data Files, Reporting Years 1987-2024 (US public domain). Series: per-facility-chemical Form R/A point-source air release '5.2 - STACK AIR' in pounds, Pounds-unit rows only (dioxin gram rows excluded), on an exact 0.001-lb decimal lattice. The material is about 44% exact zeros with heavy round-number and range-code mass (5, 250, 1, 0.1, 0.01, 0.001). Published row order. One national reporting-year file per sample. Float64

- Candidate id: `epa_tri_basic_stack_air_release_lbs_f64`
- Width: float64
- Quantity: Annual stack (point-source) air emissions of one listed toxic chemical from one facility, in pounds, as estimated and reported by the facility on TRI Form R (basis-of-estimate codes: monitoring, mass balance, emission factors, range codes)
- Source: https://www.epa.gov/toxics-release-inventory-tri-program/tri-basic-data-files-calendar-years-1987-present
- Resources: https://data.epa.gov/efservice/downloads/tri/mv_tri_basic_download/2022_US/csv, https://data.epa.gov/efservice/downloads/tri/mv_tri_basic_download/1987_US/csv, https://data.epa.gov/efservice/downloads/tri/mv_tri_basic_download/2024_US/csv
- License: US public domain (EPA data, 17 U.S.C. 105; EPA Standard Open Data License). TRI data are public by statute under EPCRA s.313.
- License evidence: https://edg.epa.gov/EPA_Data_License.html
- License quote: Unless otherwise specified, all data produced by the U.S EPA is by default in the public domain and is not subject to domestic copyright protection under 17 U.S.C. § 105.
- Natural record: One national TRI Basic Data File for one reporting year (about 80k Form R/A rows, 127 columns). The sample is that year's '53. 5.2 - STACK AIR' column for rows whose '51. UNIT OF MEASURE' is 'Pounds', in published row order. An optional second homogeneous series is '52. 5.1 - FUGITIVE AIR' from the same rows.
- Estimated samples: 38
- Estimated primary values: 3,000,000
- Estimated download bytes: 2,200,000,000
- Estimated primary bytes: 24,000,000
- Decode path: curl -fL each year's CSV (data.epa.gov ignores Range and streams whole files of about 0.4-64 MB, so use curl -C - with the speed-limit pattern). Python csv.reader with latin-1 encoding, locate columns by header name, filter UNIT OF MEASURE == 'Pounds', float() on the fixed 3-decimal text (blank means not reported: count and skip), struct.pack('<d').
- Novelty kind: new_modality
- Measurement type: facility_toxic_chemical_release_mass
- Instrument line: epa_tri_form_r_facility_release_estimate
- Archive collection: data.epa.gov/efservice/downloads/tri
- Novelty evidence: novelty.py --terms 'toxics release', 'release inventory', ghgrp: no recipe, registry, ledger or downstream matches. No accepted manifest references data.epa.gov. The vocabulary has no facility chemical-release inventory type; the nearest EPA families are hourly CEMS time series (pudl_epamats mercury lbs, pudl_epacems so2 lbs in the pipeline), a different generation process: continuous hourly monitoring versus annual facility estimates with range codes. The --url check crashed (novelty.py urlparse bug), so I relied on terms and type: --type facility_toxic_chemical_release_mass --archive data.epa.gov gives 0/0.
- Homogeneity: One quantity (stack air release), one unit (pounds; the 814 'Grams' dioxin-category rows in 2022 are excluded), one reporting form family, one fixed 3-decimal print lattice in every year file. Every year comes from the same national file layout (header identical for 1987, 2005, 2022, 2024).
- Risks: (1) Thin kept signal behind the download: about 640 KB of primary per year versus about 55 MB of CSV, roughly 1%, or about 2% with the fugitive-air series. That is still about 24-48 MB absolute, and no leaner bulk source exists (the Envirofacts TRI_RELEASE_QTY narrow table lacks units and year and needs deep paging over 32.7M rows). (2) Width: values are 0.001-lattice decimals; 65% of total-release values are float32-exact integers. An i64 milli-lb form would rarely exceed 2^32, so f64 decimal is the natural representation, but a judge may question it. (3) Strict v2 neighbours might be other round-number-heavy money/amount f64 families (CMS charges, CEMS lbs). (4) While probing I accidentally fetched two full year files (2022 and 2023, about 109 MB) because the server ignores Range.
- Probe evidence: GET of 1987, 2005 and 2024 national CSVs returns HTTP 200 with the standard 127-column header and data rows (stopped after 4 s). Locally analysed 2022 file (64,052,807 bytes, 80,390 rows): units Pounds 79,576 / Grams 814. STACK AIR (Pounds) printed with exactly 3 decimals in 100% of rows. 44.4% zeros, 14,888 distinct values, top values 0, 5, 1, 250, 0.1, 2, 3, 4, 0.01, 0.001, max 7,119,709. As little-endian f64: zlib 4.22x, xz 5.61x. TOTAL RELEASES for comparison: 22% zeros, zlib 2.77x.

Proposed by the autocollect scout on 2026-12-24 (transcript `.data/pipeline/logs/scout_64bit/scout.20261224_233022_689758.jsonl`).
