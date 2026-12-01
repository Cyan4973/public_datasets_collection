# U.S. EIA-930 Hourly Electric Grid Monitor (2018 H2 - 2025 H2): Balancing-Authority Hourly Demand, Net Generation and Total Interchange as Reported (Integer MW), Int32

- Candidate id: `eia930_ba_hourly_balance_mw_i32`
- Width: int32
- Quantity: Hourly integrated operating values reported by each U.S. balancing authority (about 65 BAs) on Form EIA-930, in integer megawatts: Demand (MW), Net Generation (MW) and Total Interchange (MW, signed). Only the raw reported columns are used, not the EIA Imputed/Adjusted variants.
- Source: https://www.eia.gov/electricity/gridmonitor/
- Resources: https://www.eia.gov/electricity/gridmonitor/sixMonthFiles/EIA930_BALANCE_2018_Jul_Dec.csv, https://www.eia.gov/electricity/gridmonitor/sixMonthFiles/EIA930_BALANCE_2024_Jan_Jun.csv, https://www.eia.gov/electricity/gridmonitor/sixMonthFiles/EIA930_BALANCE_2025_Jul_Dec.csv
- License: Public domain (U.S. Government work)
- License evidence: https://www.eia.gov/about/copyrights_reuse.php
- License quote: U.S. government publications are in the public domain and are not subject to copyright protection. You may use and/or distribute any of our data, files, databases, reports, graphs, charts, and other information products that are on our website
- Natural record: One balancing authority x one six-month BALANCE file x one quantity: about 4,344-4,416 hourly integer values in UTC order.
- Estimated samples: 2,900
- Estimated primary values: 12,700,000
- Estimated download bytes: 560,000,000
- Estimated primary bytes: 51,000,000
- Decode path: curl the 15 six-month BALANCE CSVs (EIA930_BALANCE_<YYYY>_<Jan_Jun|Jul_Dec>.csv, 2018 Jul_Dec to 2025 Jul_Dec), about 42 MB each. The server ignores Range, so download whole files. csv.reader with the header row; columns 'Balancing Authority', 'UTC Time at End of Hour', 'Demand (MW)', 'Net Generation (MW)', 'Total Interchange (MW)'. Strip thousands separators, then int() and struct.pack('<i'). Group by BA and sort by UTC. Empty cells are missing values: split at gaps or drop BA-halves above a set missing fraction, with the same policy in verify.sh.
- Novelty kind: new_source
- Measurement type: grid_balancing_authority_hourly_operations
- Instrument line: Form EIA-930 balancing-authority EMS hourly integrated reports
- Archive collection: eia_gridmonitor
- Novelty evidence: novelty.py --url https://www.eia.gov/electricity/gridmonitor/ --terms EIA-930 'balancing authority' gridmonitor: no matches in recipes, registry, ledger or downstream. Existing EIA recipes are petroleum price series. The nearest vocabulary type, energy_load_series, covers household, appliance and client metering (e.g. electricity_load_diagrams_uci f32 kW), not system-level BA demand, generation and interchange in integer MW. zlsim feature pre-screen on one 2024 H1 BA-half each (demand as int32): PJM nearest 0.0557 (fcc webget u32), CISO 0.0804, AECI 0.0576, ERCO 0.0645. All above 0.05.
- Homogeneity: One form (EIA-930), one unit and tick lattice (1 MW integers), hourly cadence, one generation process (BA operator reports). Magnitude varies by BA (about 100 to 150,000 MW) but the lattice and unit do not. Each of the three quantities is its own series. Generation-by-fuel columns are excluded to avoid solar/nuclear regime mixing.
- Risks: (1) Weakest of the three on genuinely new nature: aggregate grid-operations data, adjacent to energy_load_series. Pre-screen distances are 0.056-0.08, so the largest BAs sit near the redundancy line. (2) Extraction ratio is about 11:1 (560 MB CSV for about 51 MB kept); there is no leaner keyless source, since the EIA API v2 needs a key. (3) Raw reported values contain operator spikes, zeros and gaps, which need an explicit missing-value policy. (4) The BA set changes over time, so report the realized sample count. (5) eia.gov ignores HTTP Range: use HEAD for liveness checks.
- Probe evidence: HEAD 200 for EIA930_BALANCE_2018_Jul_Dec.csv, 2024_Jan_Jun.csv (content-length 41,742,812), 2025_Jan_Jun.csv and 2025_Jul_Dec.csv. The 2024 H1 file was parsed (one full 42 MB transfer, because Range was ignored): 46 columns including Demand/Net Generation/Total Interchange (MW) with Imputed/Adjusted variants, and first data row 'AECI,01/01/2024,1,...,3216,3045,2903,-142,...'. The EIA copyright page was fetched and quoted.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_193849_805846.jsonl`).
