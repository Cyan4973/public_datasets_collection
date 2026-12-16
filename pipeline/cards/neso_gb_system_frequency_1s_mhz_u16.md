# NESO (GB Electricity System Operator) Historic System Frequency: Great Britain Synchronous-Area Grid Frequency at 1 Hz, Monthly Files 2014-2026 (January and July), Native 0.001 Hz Lattice as Integer Millihertz UInt16

- Candidate id: `neso_gb_system_frequency_1s_mhz_u16`
- Width: uint16
- Quantity: GB transmission-system electrical frequency, one reading per second, published by NESO with 0.001 Hz resolution (e.g. 49.987 Hz). Stored as integer millihertz (49987), an exact fixed-point form of the published 3-decimal values.
- Source: https://www.neso.energy/data-portal/system-frequency-data
- Resources: https://api.neso.energy/api/3/action/package_show?id=system-frequency-data, https://api.neso.energy/dataset/cb1cc925-ecd8-4406-b021-3a3f368196e1/resource/0cd6ff2e-62ca-4fbf-8417-18b3539530e6/download/f-2014-1.csv, https://api.neso.energy/dataset/cb1cc925-ecd8-4406-b021-3a3f368196e1/resource/4175d58a-0247-46e2-8d4d-f32210f61887/download/fnew-2026-10.csv
- License: NESO Open Data Licence (OGL-style: worldwide, royalty-free, perpetual; copy, publish, adapt, and commercial use permitted; attribution 'Supported by National Energy SO Open Data')
- License evidence: https://www.neso.energy/data-portal/neso-open-licence
- License quote: worldwide, royalty-free, perpetual, non-exclusive licence to use the Information ... copy, publish, distribute and transmit the Information; adapt the Information; exploit the Information commercially and non-commercially. The CKAN package_show for system-frequency-data reports license_title 'NESO Open Data Licence'.
- Natural record: One NESO monthly historic-frequency file (f-YYYY-M.csv / fnew-YYYY-M.csv, or the same CSV inside the .zip resources NESO uses for some months), i.e. one calendar month of 1-s readings, about 2.68M values. Sample = the month's frequency column in file order.
- Estimated samples: 26
- Estimated primary values: 69,700,000
- Estimated download bytes: 1,900,000,000
- Estimated primary bytes: 139,400,000
- Decode path: download.sh: curl -fL -C - each pinned resource URL from package_show (155 resources: CSV and some ZIPs, e.g. fnew-2020-7.zip, fnew-2021-7.zip). Python stdlib: zipfile for ZIP months, csv for 'dtm,f' rows. Parse f as a decimal string, convert to integer mHz exactly (Decimal(f)*1000, assert integral), check range 47000-52000, emit little-endian uint16. Timestamp formats differ (2014 'dd/mm/yyyy hh:mm:ss', 2026 ISO); they are only used for an optional auxiliary gap count. Blank/Null rows are dropped and counted, with the policy documented.
- Novelty kind: new_source
- Measurement type: grid_frequency
- Instrument line: neso_gb_system_frequency_meter
- Archive collection: api.neso.energy
- Novelty evidence: novelty.py --url https://api.neso.energy/... --terms neso frequency: no URL, recipe, registry or ledger match for NESO. The only grid_frequency family is fingrid_nordic_grid_frequency_10hz_f32 (32-bit, different system operator, synchronous area and sampling), and --type grid_frequency --archive api.neso.energy shows 0 same-archive entries. There is no grid-frequency family at 16 bits locally or downstream (--list-width 16).
- Homogeneity: One quantity (GB system frequency), one publisher and meter chain, one cadence (1 s), one unit and lattice (0.001 Hz). January and July of each year 2014-2026 keep seasonal balance without mixing regimes. Do not mix in other NESO feeds (demand, response). Probe of 14,344 s from Oct 2026: range 49867-50139 mHz, 273 distinct values, value entropy 7.8 bits, delta entropy 2.8 bits, zlib 2.48x, i.e. a mean-reverting random walk on a coarse lattice. That is structurally unlike the saturated ~1.2x noisy 16-bit waveforms.
- Risks: (1) Strict v2: a smooth, slowly varying u16 random walk could sit close to other slow 16-bit series (e.g. CTG fetal heart rate u16 or smooth geophysical grids). The high compressibility and narrow lattice make a clone less likely but not impossible. (2) Mixed CSV/ZIP resource formats and two timestamp formats; the builder must pin resource ids, sizes and checksums. (3) Resource HEAD returns 403 after the 302 redirect but GET and Range work; liveness checks should use a 1-byte ranged GET with -L. (4) Some decimals print with fewer than 3 digits ('50', '50.0'); convert with Decimal, not float. (5) The ~1.9 GB download can be cut to ~1 GB with one month per year (13 samples, ~35M values) if the cap requires it.
- Probe evidence: package_show lists 155 monthly resources (Jan 2014 to Nov 2026). The redirected GET of f-2014-1.csv returned 'dtm,f / 01/01/2014 00:00:00,50.031 ...'; a ranged GET of fnew-2026-10.csv returned 206 with Content-Range bytes 0-0/74694122; f-2014-1.csv is 74,675,888 bytes. A 400 KB prefix of fnew-2026-10 gave the stats in homogeneity_notes, with decimals in {0,1,2,3} only. The licence page was fetched and quoted.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_16bit/scout.20261216_024828_950525.jsonl`).
