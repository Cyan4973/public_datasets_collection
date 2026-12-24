# US Census Bureau / BTS Commodity Flow Survey Public Use Microdata, 2012, 2017 and 2022 (US Government work, public domain). Per-shipment declared value (SHIPMT_VALUE, whole US dollars, about 1 to 6.6e7) of every sampled establishment freight shipment, in published row order (SHIPMT_ID). One origin state x survey year per sample. UInt32

- Candidate id: `census_cfs_puf_shipment_value_usd_u32`
- Width: uint32
- Quantity: Market value in whole US dollars of each individual sampled outbound freight shipment from a US establishment (all modes: truck, rail, water, air, parcel, pipeline, multimodal). Heavy-tailed over about eight decades.
- Source: https://www2.census.gov/programs-surveys/cfs/datasets/
- Resources: https://www2.census.gov/programs-surveys/cfs/datasets/2012/2012-pums-files/cfs-2012-pumf-csv.zip, https://www2.census.gov/programs-surveys/cfs/datasets/2017/cfs-2017-puf-csv.zip, https://www2.census.gov/programs-surveys/cfs/datasets/2022/cfs_2022_pums.zip, https://api.census.gov/data/2017/cfsexport.json
- License: Public domain (US Government work, 17 U.S.C. 105). The Census machine-readable catalog lists CFS under CC0 1.0.
- License evidence: https://api.census.gov/data/2017/cfsexport.json
- License quote: Census Bureau data catalog entry '2017 Commodity Flow Survey - Exports Series', publisher U.S. Census Bureau: "license": "https://creativecommons.org/publicdomain/zero/1.0/". The PUF is produced by Census and BTS federal employees, and 17 U.S.C. 105 says 'Copyright protection under this title is not available for any work of the United States Government'. This is the same evidence pattern as the accepted census_cbp recipe.
- Natural record: One shipment record holds one value. Natural files are the three survey-year PUFs. Samples are one origin state (ORIG_STATE) x survey year partition in file order, the same pattern as the accepted HMDA state x year recipes. About 51 x 3 samples; small states hold about 20k shipments, California about 600k.
- Estimated samples: 153
- Estimated primary values: 40,000,000
- Estimated download bytes: 888,000,000
- Estimated primary bytes: 160,000,000
- Decode path: curl the three zips (88 MB, 122 MB, 678 MB). Each holds a single deflated CSV: cfs_2012_pumf_csv.txt (376 MB), CSV.csv (500 MB) and cfs_2022_pums.csv (2.82 GB). Stream them through zipfile and csv in the stdlib. Read the SHIPMT_VALUE column (plain integer dollars in every file; header verified for all three years), group by ORIG_STATE, and write uint32 LE. Reject values above 4,294,967,295 or below 0.
- Novelty kind: new_quantity
- Measurement type: freight_shipment_declared_value
- Instrument line: US Census Bureau / BTS Commodity Flow Survey establishment shipment sample (Public Use Microdata File)
- Archive collection: www2.census.gov/programs-surveys/cfs/datasets
- Novelty evidence: novelty.py --terms cfs / 'commodity flow' / shipmt returns nothing relevant (only unrelated 'cfs' streamflow units). The commodity_shipment_lot_weight type has only usda_fgis_export_grain_lot_weight_lb_u32 (grain lot weights). international_trade_flow has only CEPII BACI f64. No shipment-level domestic freight value family exists locally or downstream.
- Homogeneity: One quantity: shipment value in nominal whole USD, with the same column name and definition in all three PUFs. One generation process (CFS establishment shipment sample with PUF disclosure protection). Only SHIPMT_VALUE is primary. SHIPMT_WGHT and distance are siblings and must not be bundled. The 2022 release is a renamed 'PUMS' with SECTOR replacing NAICS and no QUARTER or ROUTED distance, but SHIPMT_VALUE is unchanged.
- Risks: (1) Width: in the 2017 head sample (9,710 rows) the median is $727, only 2.8% of values exceed 65,535, and the max is 65,884,863. The upper bytes are used, but most mass sits in the u16 range, so a judge may question it. It is not hollow like LRO LAMP, where no value exceeded 65,535. (2) Strict v2: heavy-tailed log-normal monetary u32 tables already exist (FDIC deposits, CBP payroll, 13F shares, HMDA, SBA). The clone risk is moderate and fdist was not measured. (3) The 2022 zip is 678 MB (2.8 GB CSV), dominating the download. The builder may cap to 2012+2017 if the per-candidate byte cap is tight. (4) The 2022 row count (estimated at about 30M from file size) has not been verified.
- Probe evidence: The www2.census.gov directory listings for 2012, 2017 and 2022 are live. HEAD returned 200 for cfs-2017-puf-csv.zip (121,629,613 B) and cfs_2022_pums.zip (677,530,696 B). Central directories read by range: 2012 has one member cfs_2012_pumf_csv.txt (376,025,875 B uncompressed); 2017 has CSV.csv (499,959,411 B); 2022 has cfs_2022_pums.csv (2,824,487,751 B). Inflated head ranges show the headers include SHIPMT_VALUE in all three years, with integer values (first 2017 rows: 4380, 56, 255, 250 ...).

Proposed by the autocollect scout on 2026-12-24 (transcript `.data/pipeline/logs/scout_32bit/scout.20261224_090451_262052.jsonl`).
