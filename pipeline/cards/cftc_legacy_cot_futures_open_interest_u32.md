# CFTC Commitments of Traders, Legacy Futures-Only Historical Reports (US Government, Public Domain), 1986-2026: Per-Market Per-Report-Date Total Open Interest in Contracts (UInt32) and Published Week-over-Week Change in Open Interest (Int32), One Annual Report File per Sample

- Candidate id: `cftc_legacy_cot_futures_open_interest_u32`
- Width: uint32
- Quantity: 'Open Interest (All)', the total open futures contracts per contract market per report date (integer contracts, 0 to tens of millions), as u32. Optional second series: 'Change in Open Interest (All)', the CFTC-published signed change since the previous report, as i32. Native file order (market blocks, dates descending).
- Source: https://www.cftc.gov/MarketReports/CommitmentsofTraders/HistoricalCompressed/index.htm
- Resources: https://www.cftc.gov/files/dea/history/deacot1986.zip, https://www.cftc.gov/files/dea/history/deacot2023.zip, https://www.cftc.gov/files/dea/history/deacot2026.zip
- License: US Government work, public domain (CFTC website copyright policy)
- License evidence: https://www.cftc.gov/WebPolicy/index.htm
- License quote: Government information at the CFTC website is in the public domain. Public domain information may be freely distributed and copied, but it is requested that in any subsequent use the CFTC be given appropriate acknowledgement.
- Natural record: One annual legacy futures-only COT file deacotYYYY.zip -> annual.txt (all reporting markets x all report dates of that year). Per-year files exist for 1986-2026 (41 files; 2026 is partial, so pin or exclude it).
- Estimated samples: 40
- Estimated primary values: 400,000
- Estimated download bytes: 45,000,000
- Estimated primary bytes: 1,600,000
- Decode path: curl the zip. Python zipfile + csv (129-column CSV, header row; columns 'Open Interest (All)' and 'Change in Open Interest (All)' located by name), strip, int(), check ranges, write little-endian u32/i32. Probe: range-GET of the first 40 KB of the 1986 and 2023 zips, raw-inflated, showed the header and rows (e.g. WHEAT-SRW CBT 2023-12-26 OI 362050, change 10701).
- Novelty kind: new_source
- Measurement type: futures_open_interest
- Instrument line: cftc_cot_legacy_futures_only
- Archive collection: cftc.gov/files/dea/history
- Novelty evidence: novelty.py --url deacot2023.zip with terms commitments, 'open interest', cftc: no matches in recipes, registry, ledger or downstream. measurement_type futures_open_interest is absent from the vocabulary (the nearest are exchange_order_message_counts and market_ohlcv_bars).
- Homogeneity: One report type (legacy, futures-only), one unit (contracts), one publisher process. Disaggregated, TFF and futures+options files are left out because they repeat or alter the same OI. Reporting cadence changes from semi-monthly (1986-1991) to weekly, but the quantity is unchanged. OI values commonly exceed 65535 (e.g. 115,765-460,210 in the wheat rows), so u32 is honest.
- Risks: Small primary volume (about 1-2 MB over 40 samples; 1986 has only about 1,200 rows, still above the 1,000-value median floor). The change-in-OI series is largely derivable from consecutive OI rows, so the judge may keep OI only. Per-market weekly trajectories are smooth, so Strict v2 could find a near neighbour among smooth integer panels. The file name case differs across years (Annual.TXT vs annual.txt).
- Probe evidence: CFTC HistoricalCompressed index lists deacot1986..deacot2026 plus deacot1986_2016.zip. HEAD of deacot2023.zip gives 200, 2,116,244 B. The zip central directory shows 1986 Annual.TXT 1,414,215 B unpacked, 2000 3,671,998 B, 2023 annual.txt 17,524,873 B. The header has 129 columns, including 'Open Interest (All)' and 'Change in Open Interest (All)'.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_32bit/scout.20261220_122800_047771.jsonl`).
