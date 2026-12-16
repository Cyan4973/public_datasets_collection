# French Government Fuel-Price Open Data (prix-carburants.gouv.fr / donnees.roulez-eco.fr annual archives 2007-2025, Licence Ouverte): Complete Per-Station Retail Diesel (Gazole) Posted-Price Change History, Native Milli-Euro per Litre Integers as UInt16

- Candidate id: `roulezeco_fr_station_gazole_price_history_u16`
- Width: uint16
- Quantity: Posted retail pump price of diesel (Gazole) at one French fuel station at each price update, in EUR/litre on the native 0.001 EUR lattice. Pre-2015 files store integers such as valeur="1189"; recent files store "1.706". Both are stored as integer milli-euros, 500-2300 in practice, with strong charm-pricing last-digit structure (9 dominant) and many repeated values.
- Source: https://www.prix-carburants.gouv.fr/rubrique/opendata/
- Resources: https://donnees.roulez-eco.fr/opendata/annee/2008, https://donnees.roulez-eco.fr/opendata/annee/2024, https://donnees.roulez-eco.fr/opendata/annee/<YYYY>
- License: Licence Ouverte / Open Licence (Etalab 2.0)
- License evidence: https://www.prix-carburants.gouv.fr/rubrique/opendata/
- License quote: Ces données sont référencées sur la plate-forme des données publiques de l'État (www.data.gouv.fr) et sont fournies sous la " Licence ouverte / Open licence ". ... Les archives annuelles sont disponibles à partir de l'année 2007 aux URL suivantes : https://donnees.roulez-eco.fr/opendata/annee/2025 (ZIP 31Mo) ...
- Natural record: One station's (pdv id) complete Gazole price-update history across all annual archives 2007-2025, in update-time (maj) order. A single station-year is too short (median 78 updates in 2008, 88 in 2024), so the entity's full multi-year series is the record.
- Estimated samples: 12,000
- Estimated primary values: 18,000,000
- Estimated download bytes: 420,000,000
- Estimated primary bytes: 36,000,000
- Decode path: curl the 19 annual zips (14.9 MB for 2008 up to about 31 MB for 2025; the server ignores Range, so download each file whole). Use stdlib zipfile for the single XML member (ISO-8859-1, 109 MB in 2008, 337 MB in 2024). Parse with xml.etree iterparse over <pdv id> and <prix nom="Gazole" maj=... valeur=...>. Convert valeur to integer milli-euros: integer strings as-is, decimals via exact Decimal*1000 with an integrality check. Merge per pdv id across years, sort by maj (normalising the two timestamp formats), dedupe exact duplicate (maj, valeur) rows that straddle year files, and emit uint16 LE per station.
- Novelty kind: new_source
- Measurement type: retail_posted_price
- Instrument line: French Ministry of Economy fuel-price transparency reporting (prix-carburants.gouv.fr)
- Archive collection: donnees.roulez-eco.fr opendata annual archives
- Novelty evidence: novelty.py --url https://donnees.roulez-eco.fr/opendata/annee: no URL matches. Terms carburant/fuel/gasoline hit only nrel_resstock (64-bit loads) and ourworldindata_energy_mix (32-bit), with no registry or ledger entries. The corpus has no retail posted-price data. financial_price_series holds only EIA petroleum and Treasury yields at 32/64 bits, and Binance tick prices are at 64 bits.
- Homogeneity: One quantity (diesel posted price, milli-EUR/L, one national regulatory reporting system) and one fuel type. SP95, SP98, E10, E85 and GPLc are siblings or other fuels and are excluded. Price levels drift over 2007-2025 (about 900-2100), but unit and lattice stay identical.
- Risks: (1) MEDIAN FLOOR IS THE MAIN RISK. Mean Gazole updates per station-year were 91 (2008) and 140 (2024), and stations live about 10-12 of the 19 years, so the median station history is estimated at only about 900-1,500. The builder must compute it, and must not filter stations by length to pass the floor. If the median is below 1,000, reject rather than fall back to per-year file concatenation (rule 8). (2) Rare data-entry outliers (1 or 7765 milli-euro seen) are real upstream values. Keep them (they fit u16) or document them. (3) Irregular update timing is not represented in the value stream. (4) The scout exceeded the probe budget here: Range was ignored and both 2008 and 2024 zips (42 MB) were fetched whole, analysed once, and deleted.
- Probe evidence: HEAD: /opendata/annee/2008 200 application/zip 14,935,129 B (PrixCarburants_annuel_2008.zip); 2015 19,408,745 B; 2024 27,395,110 B. Range header is advertised but ignored, so a full body came back. 2008 XML: 7,789 stations, Gazole on 7,785, Gazole station-year series median 78, p90 160, total 706,705 values, values 897..1,570 (0.1-99.9 pct), last digit 9 in 34%, zlib on u16 2.15x, zero deltas 17%. 2024 XML: 9,557 stations, Gazole on 9,546, series median 88, p90 364, total 1,332,376, values 1,509..2,087, zlib 2.56x, zero deltas 37%. Licence text verified on prix-carburants.gouv.fr/rubrique/opendata.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_16bit/scout.20261216_045428_713189.jsonl`).
