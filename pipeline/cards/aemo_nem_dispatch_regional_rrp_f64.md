# AEMO National Electricity Market (Australia) 5-Minute Dispatch Regional Reference Prices (DISPATCHPRICE.RRP, NSW1/QLD1/SA1/TAS1/VIC1, MMSDM Monthly Archive 2019-2026), Float64

- Candidate id: `aemo_nem_dispatch_regional_rrp_f64`
- Width: float64
- Quantity: Regional Reference Price (AUD/MWh) from the NEMDE 5-minute dispatch run (MMS table DISPATCHPRICE, column RRP, Oracle NUMBER(15,5)). This is the LP market-clearing shadow price, published with 5 decimals (e.g. 180.60374), ranging from the market floor of -1000 to the cap (>15,000), with negative-price and spike regimes.
- Source: https://nemweb.com.au/Data_Archive/Wholesale_Electricity/MMSDM/
- Resources: https://nemweb.com.au/Data_Archive/Wholesale_Electricity/MMSDM/2024/MMSDM_2024_06/MMSDM_Historical_Data_SQLLoader/DATA/PUBLIC_DVD_DISPATCHPRICE_202406010000.zip, https://nemweb.com.au/Data_Archive/Wholesale_Electricity/MMSDM/2019/MMSDM_2019_01/MMSDM_Historical_Data_SQLLoader/DATA/PUBLIC_DVD_DISPATCHPRICE_201901010000.zip, https://www.aemo.com.au/privacy-and-legal-notices/copyright-permissions
- License: AEMO general copyright permission: any purpose, with attribution
- License evidence: https://web.archive.org/web/2025id_/https://www.aemo.com.au/privacy-and-legal-notices/copyright-permissions
- License quote: In addition to the uses permitted under copyright laws, AEMO confirms its general permission for anyone to use AEMO Material for any purpose, but only with accurate and appropriate attribution of the relevant AEMO Material and AEMO as its author. You do not need to obtain specific permission to use AEMO Material in this way.
- Natural record: One NEM region's 5-minute dispatch RRP series for one calendar month: one region within one monthly MMSDM DISPATCHPRICE file, about 8,640-8,928 values, INTERVENTION=0 rows only.
- Estimated samples: 470
- Estimated primary values: 4,060,000
- Estimated download bytes: 170,000,000
- Estimated primary bytes: 32,500,000
- Decode path: download.sh fetches the monthly PUBLIC_DVD_DISPATCHPRICE_YYYYMM010000.zip for 2019-01 to 2026-10 (MMSDM_YYYY_MM/MMSDM_Historical_Data_SQLLoader/DATA/) with curl and pins sizes. build.sh uses zipfile to read the single CSV in AEMO 'C/I/D' row format. It finds the column index of RRP from the 'I,DISPATCH,PRICE,...' header row (the schema version can change between years, so it must key on header names). It keeps 'D' rows with INTERVENTION=0, sorts by SETTLEMENTDATE per REGIONID, parses float(RRP) and packs '<d'. Probe: the June 2024 head inflated to 5,301 D rows, with RRP values '180.60374','173.00503','195.49998','150.2',...
- Novelty kind: new_quantity
- Measurement type: electricity_market_clearing_price
- Instrument line: aemo_nemde_dispatch
- Archive collection: aemo_nemweb_mmsdm
- Novelty evidence: novelty.py --url on the nemweb MMSDM root: no match. Terms nemweb, aemo, 'dispatch price': no hits anywhere. --type electricity_market_price and --archive nemweb.com.au: 0 and 0. Corpus price families are EIA petroleum daily spot prices (2 dp) and Binance crypto tick or kline prices. Neither is a 5-minute LP-cleared power price with negative prices and administered caps. grid_frequency (Fingrid) and energy_load_series are physical, not market, quantities.
- Homogeneity: One table and column, one unit (AUD/MWh), one market-clearing process (NEMDE 5-min dispatch, unchanged cadence across the 2021 five-minute-settlement reform, which changed settlement rather than dispatch). Five regions share the same price lattice and bounds. Intervention-pricing rows are excluded to avoid duplicate intervals.
- Risks: (1) The values are 5-decimal fixed-point text decoded to f64. Low mantissa bits look random, as with other processed f64 prices, so the zlsim gate (versus EIA prices, Binance prices, or smooth f64 fields) is the main risk. The regime structure (floor and cap spikes, long negative runs in SA1/VIC1) should help. (2) The DISPATCHPRICE column order changed across MMS data-model versions, so the builder must use the I-row header. (3) aemo.com.au is behind Cloudflare: the licence page was read via the Wayback Machine, while nemweb.com.au downloads are open (HTTP 206). (4) The 2019 start is a choice; older months (back to 2009) exist with a different folder layout, and the claimed scope must match.
- Probe evidence: One-byte range GETs on the 2019-01 and 2024-06 DISPATCHPRICE zips returned 206. The MMSDM year index lists 2009 to 2026, and 2026 has months 01-10. A 200 KB range of the 2024-06 zip inflated to the 'I,DISPATCH,PRICE,4,SETTLEMENTDATE,RUNNO,REGIONID,DISPATCHINTERVAL,INTERVENTION,RRP,...' header and 5,301 D rows. The AEMO copyright page was read from the 2025 Wayback snapshot (the quote above).

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_64bit/scout.20261130_064217_105210.jsonl`).
