# USDA AMS FGIS export grain lot weight (Pounds) uint32 development

## Outcome

Accepted `usda_fgis_export_grain_lot_weight_lb_u32`. It holds the per-certificate export lot weight in whole pounds from the USDA AMS Federal Grain Inspection Service (FGIS) yearly export grain inspection files, CY1983 to CY2025.

This is a new source and a new quantity for the corpus. No local, registry or downstream family carries commodity shipment lot weights. The nearest local 32-bit families are other US federal per-record integer columns, such as BOEM OGOR-A volumes and FHWA HPMS AADT. Strict v2 measures OK.

## Source and rights

- Source: `https://fgisonline.ams.usda.gov/ExportGrainReport/CYyyyy.csv`, linked from the AMS "FGIS Data and Statistics" page as "Export Grain Totals (Yearly)".
- Files: 43 calendar-year CSVs, CY1983-CY2025, 319,851,694 bytes.
- Pins: byte size, HTTP Last-Modified (with a 600 s tolerance for skew between the two load-balanced backends) and SHA-256 for every file.
- CY2026 is excluded because FGIS rewrites it weekly.
- License: work of a US federal agency, public domain under 17 U.S.C. 105. FGIS gives no explicit license sentence. The statutory basis is the same one used by 26 accepted manifests, including BOEM OGOR-A.
- Rows describe certificates, carriers, ports and destinations, which are business and logistics records. Only Pounds is emitted.

## Shape and conversion

- **Natural record.** Each CSV has one header (112 columns, identical in every year) and one row per export inspection certificate. `Serial No.` has no duplicates within any year. Each sample is one calendar-year file's `Pounds` column in native file order (week-ending date order, then FGIS row order). Years are never concatenated.
- **Conversion.** `Pounds` is located by its stripped header name, parsed as an ASCII digit string, asserted to lie in 1..2^32-1, and written as little-endian uint32.
- **Not emitted.** `1000 Bushels` and `Metric Ton` are FGIS conversions of Pounds and serve only as unit and rescale checks. Grade-factor decimals and text fields are not emitted either.
- **Missing values.** Blank Pounds would be excluded and counted; there are 0. Zero Pounds rows are excluded and counted: 8 in total (CY2017 1, CY2018 1, CY2024 1, CY2025 5). A non-digit value, an overflow, or a field-count mismatch is fatal. A year would be dropped for more than 5% missing, fewer than 1,000 kept rows, or a Metric Ton mismatch; none was dropped.
- **Variation within the family.**
  - CY1983-84 are recorded to the nearest 1,000 lb (GCD 1000).
  - From 1985 on, values are whole pounds.
  - After 2013, container lots carry nominal multiples of 54,000 lb, so entropy falls from about 12 to about 7 bits per value.
  - Medians move from 16-33M lb (vessel era) to 0.86-1.0M lb (container era).
  - Unit and scale stay the same throughout.

## Accepted output

- Primary samples: 43 (CY1983-CY2025)
- Primary values: 577,597
- Primary bytes: 2,310,388
- Minimum sample: 5,306 values (CY1986)
- Median sample: 8,492 values
- Maximum sample: 27,061 values (CY2024)
- Value range: 1 to 252,340,000 lb
- Share of values above 2^16: 0.89-1.00 per year. Above 2^24: 0.16-0.64 per year.
- Most common single value: at most 17.5% of a sample (1,080,000 lb container lots).
- Aggregate decoded SHA-256 (samples in index order): `19a8ab940bd56174dd839ed5f5895d13923b189d777a96c0e428679ff1010c39`
- Strict v2: OK. Best brute-force ratio 1.976, top operation `zl.divide_by_gcd`, gap_pct -3.6. Nearest family `nd:h1__collection0._0.Q2elec` at fdist 0.106, d_bf 0.33, c_top3 0.079: not a clone.

## Judge checks

- `gate.py staging/usda_fgis_export_grain_lot_weight_lb_u32`: PASS, no warnings.
- Ran `verify.sh` myself: SHA-256 pins verified, and all 43 samples matched byte for byte an independent regex-tokenizer re-derivation. Index fields, ingest_stats and manifest totals all agree.
- Confirmed build.sh and verify.sh use only local files; the scripts contain no network calls and no credentials.
- Decoded every sample with `struct` and recorded per-year percentiles, GCD, multiple-of-1000 share, entropy, top values and adjacent-equal share. There are no degenerate, filled or near-duplicate samples.
- Broke CY1983, 1990, 2005, 2013, 2014 and 2023 down by service and carrier type. This located the cause of the 2014 entropy break: container lots switched to nominal weights.
- Unit check is independent of the recipe code: lb per metric ton has a median of 2204.62-2204.55 in 1983, 1985, 1999, 2014 and 2025. Lb per bushel matches the FGIS standard test weights (corn and sorghum 56, wheat and soybeans 60, barley 48), so no year is rescaled.
- Inspected the malformed CY2020 vessel-name row: it has 112 fields and Pounds agrees with Metric Ton (31,137,640 lb = 14,124 t).
- `novelty.py` by URL and terms, by type/instrument/archive, and `--vocabulary`: only self-matches.
- Rights: fetched the FGIS listing page and the AMS statistics page, and confirmed the "Export Grain Totals (Yearly)" link to ExportGrainReport.
- Volume is small (around the 11th percentile of accepted recipes) but covers the whole published population of per-certificate records. It is not an aggregate, and no leaner source exists.
- Noted for later cleanup, not blocking: the manifest's "officially inspected and weighed" wording overstates provenance for the roughly 15-25% of rows with 'I' (inspection-only) or 'PS' service, whose weights are not FGIS official weighings. The field is still the certificate lot weight in the same unit.
