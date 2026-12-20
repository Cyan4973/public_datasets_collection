# Energinet Energi Data Service (CC BY 4.0) PrivateConsumptionHeatingHour: DataHub Smart-Meter Hourly Electricity Consumption of Danish Private Households per Municipality x BBR Housing Category x Heating Category, kWh to Exactly 3 Decimals Stored as Integer Wh, One Calendar Month per Sample (2022-2024), UInt32

- Candidate id: `energinet_eds_private_consumption_heating_hourly_wh_u32`
- Width: uint32
- Quantity: Aggregated metered hourly electricity consumption (ConsumptionkWh, published to exactly 0.001 kWh) of private households for one municipality/housing-category/heating-category cell, stored as exact integer watt-hours
- Source: https://www.energidataservice.dk/tso-electricity/PrivateConsumptionHeatingHour
- Resources: https://api.energidataservice.dk/dataset/PrivateConsumptionHeatingHour/download?format=csv&start=2024-01-01T00:00&end=2024-02-01T00:00&columns=TimeUTC,MunicipalityCode,HousingCategory,HeatingCategory,ConsumptionkWh, https://api.energidataservice.dk/meta/dataset/PrivateConsumptionHeatingHour, https://www.energidataservice.dk/terms-and-conditions
- License: CC BY 4.0
- License evidence: https://www.energidataservice.dk/terms-and-conditions
- License quote: Data published on Energi Data Service is subject to the conditions of Creative Commons CC-BY 4.0. Users may copy, change and distribute data freely, even for commercial purposes. (Exceptions listed only for Day-Ahead Prices, Elspot Prices, Imbalance Price, Gas Daily Balancing Price, Gas Monthly Neutral Price.)
- Natural record: One calendar month of the dataset (API time window start=YYYY-MM-01, end=next month), all rows in published order (TimeUTC-major, then municipality/housing/heating category); ConsumptionkWh column only, parsed from decimal-comma text to exact integer Wh
- Estimated samples: 36
- Estimated primary values: 17,100,000
- Estimated download bytes: 1,070,000,000
- Estimated primary bytes: 68,400,000
- Decode path: curl the /download?format=csv endpoint per month with column projection (semicolon-separated UTF-8-BOM CSV, decimal comma, e.g. '1987,084000'); Python csv module; split the decimal string, assert the digits after the 3rd decimal are zeros, int(whole)*1000+int(frac[:3]) -> uint32 little-endian via array('I'). No numpy needed.
- Novelty kind: new_source
- Measurement type: energy_load_series
- Instrument line: Danish DataHub smart electricity meters aggregated by municipality and BBR housing/heating category (hourly)
- Archive collection: energi_data_service
- Novelty evidence: novelty.py --terms energidataservice Energinet 'Energi Data Service': no matches in recipes, registry, ledger or downstream. The measurement type energy_load_series exists (UCI electricity_load_diagrams at 32 bits as kW floats, LCL u16, IDEAL u16, UK-DALE u16), but nothing comes from this archive and no family holds municipality-aggregated DataHub consumption as exact integer Wh. Values are 2.473 to 79,576.787 kWh per cell-hour; 82% exceed 65535 Wh, so the upper bytes are used. The cross-section has a period of about 650 categories per hour plus diurnal and seasonal cycles.
- Homogeneity: One quantity (private household consumption, kWh, 0.001 lattice), one publisher process (Danish DataHub smart-meter aggregation), one unit, all positive. Every sample is a monthly window of the same table. Row count per hour was a constant 650 in Jan 2024 but can change when the anonymisation rule merges categories; that is still the same quantity.
- Risks: Extraction ratio is about 6% (63 B CSV per 4 B value); the API has no gzip, so about 30 MB per month is downloaded. Cap at 36 months (2022-01..2024-12) of the 71 available. Data can be revised up to 6 months back, so pin checksums. The dataset was migrated to DataHub 3.0 in Oct 2025, so stay with pre-migration months for stability. Strict v2 could rate it close to ONS per-plant generation (if both are built) or to the EIA-930 integer MW family. Anonymisation merges create occasional coarse cells.
- Probe evidence: 2026-12-20: GET /dataset/PrivateConsumptionHeatingHour?limit=2 -> JSON rows (TimeUTC, MunicipalityCode, HousingCategory, HeatingCategory, ConsumptionkWh). The /download?format=csv&columns=... endpoint returned HTTP 200 for a 1-day window: 981,512 bytes, 15,600 rows, 24 hours x 650 rows. 0 values off the 0.001 lattice, 0 zeros, max 79,576.787. Earliest record is TimeUTC 2020-12-31T23:00. The terms page confirms CC BY 4.0.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_32bit/scout.20261220_103452_319528.jsonl`).
