# FMCSA Motor Carrier Management Information System (MCMIS) Company Census File (data.transportation.gov az4n-8mr2, US Federal Government Work): per-carrier self-reported annual vehicle miles traveled from the MCS-150 registration form (MCS150_MILEAGE, integer miles, 0 to 99,999,999), in published row (USDOT number) order, one MCS-150 mileage reporting year (2000-2025) per sample, UInt32

- Candidate id: `fmcsa_company_census_mcs150_annual_mileage_u32`
- Width: uint32
- Quantity: Annual vehicle miles traveled (VMT) of each US-registered motor carrier's fleet in the reported mileage year, as declared on its biennial MCS-150 filing (integer miles). The distribution runs from 1-mile placeholders and small owner-operators up to multi-billion-mile fleets, with strong round-number motifs (1000, 5000, 10000, 20000, 100000...) mixed with exact odometer-derived totals.
- Source: https://data.transportation.gov/Trucking-and-Motorcoaches/Company-Census-File/az4n-8mr2
- Resources: https://data.transportation.gov/resource/az4n-8mr2.csv?$select=dot_number,mcs150_mileage_year,mcs150_mileage&$where=mcs150_mileage_year='2023'&$order=dot_number&$limit=500000, https://data.transportation.gov/api/views/az4n-8mr2.json, https://data.transportation.gov/data.json
- License: US Federal Government Work (17 U.S.C. 105, public domain); DCAT accessLevel/Rights = public
- License evidence: https://data.transportation.gov/api/views/az4n-8mr2.json
- License quote: Common Core metadata: "Rights": "public", "Publisher": "Federal Motor Carrier Safety Administration" (DOT DCAT data.json accessLevel: public). The publisher is a US federal agency, so the work is not subject to copyright under 17 U.S.C. 105.
- Natural record: One carrier census row, partitioned by its own MCS150_MILEAGE_YEAR field (the year the reported mileage refers to). Sample = all carriers whose MCS-150 mileage refers to one calendar year, in published USDOT-number order. This is the same year-partition shape as the accepted MSHA quarterly and RMA SOB families. Only well-formed 4-digit years 2000-2025 are kept. 2026 is in progress and excluded. Malformed years ('201', '202', '9999') are dropped by a value-independent rule.
- Estimated samples: 26
- Estimated primary values: 2,240,000
- Estimated download bytes: 75,000,000
- Estimated primary bytes: 8,960,000
- Decode path: curl the Socrata CSV endpoint once per mileage year with $select=dot_number,mcs150_mileage_year,mcs150_mileage, $order=dot_number, and keyset or $limit/$offset paging (the largest year has about 371k rows). Python csv.reader, int(mcs150_mileage) as uint32 (max observed 99,999,999 < 2^32), struct.pack('<I'). Rows with empty mileage are skipped and counted.
- Novelty kind: new_quantity
- Measurement type: motor_carrier_annual_vehicle_miles
- Instrument line: FMCSA MCS-150 motor carrier identification report (self-declared annual VMT)
- Archive collection: data.transportation.gov
- Novelty evidence: novelty.py --terms fmcsa / mcs150 / 'carrier census': no matches in recipes, registry, ledger or downstream. Closest type: vehicle_odometer_reading (dvsa_mot_test_odometer_mileage_u32, per-vehicle odometer at test). Fleet-level annual VMT self-declared by companies is a different quantity and process: it spans 8 orders of magnitude with heavy round-number spikes. The data.transportation.gov archive only has u16 ITS DataHub families (usdot_amcd_bsm, udot spat).
- Homogeneity: Single field, single unit (miles per year), single form (MCS-150) and single process (carrier self-declaration). Year partition only, with no mixing of mcs151_mileage or other columns. Placeholder-like small values (1, 0) are genuine filings and kept as-is.
- Risks: Live table updated daily, so the builder must record the snapshot date and counts. Values are self-reported: the judge may see the round-number spikes as low-entropy, but they are the genuine motif structure. Year partitions grow strongly toward recent years (19k in 2000 to 371k in 2024), so sample sizes are uneven. The source table contains company officer names and phones; only the numeric mileage is emitted, never IDs. No explicit license string beyond the federal-work status. Possible Strict v2 proximity to other heavy-tailed u32 table columns (DVSA odometer, T-100 payload), though round-number spikes and range differ.
- Probe evidence: Socrata metadata: mcs150_mileage non-null 2,923,467, largest 99999999. SoQL group-by on mcs150_mileage_year 2000-2026 gave counts per year (2000: 19,399; 2010: 50,062; 2020: 106,569; 2023: 211,740; 2024: 370,986; 2025: 323,444; 2026: 95,094), total 2,339,266. Sample 2023 rows: 20000, 109865, 6176, 79000, 1, 3000, 700000, 12320, 1065921, 275000... The 99999999 sentinel count for 2023 is 0.

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_32bit/scout.20261221_191900_011804.jsonl`).
