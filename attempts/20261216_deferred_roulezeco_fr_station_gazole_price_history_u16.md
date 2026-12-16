# roulezeco_fr_station_gazole_price_history_u16

- Date: 2026-12-16
- Status: deferred
- Candidate dataset: Complete diesel (Gazole) posted-price update history for each French fuel station, merged across the annual archives 2007-2025, one uint16 milli-euro-per-litre series per station (pdv id).
- Source: prix-carburants.gouv.fr open data, annual ZIPs at https://donnees.roulez-eco.fr/opendata/annee/<YYYY> (Licence Ouverte / Open Licence, Etalab 2.0). The 19 frozen archives total 405,932,510 bytes. Size and SHA-256 for every year are pinned in staging sources.tsv.
- Why it looked promising: The license is clean and official. Prices sit on an exact 0.001 EUR lattice, so they map natively to uint16. The per-station series are long and irregular, about 20M values in total. The values are a genuine physical quantity: posted retail fuel prices.
- Failure class: below_floor (median natural-record length)
- What happened: The download succeeded (90 s) and the build parsed all 19 years without problems:
  - 19,954,042 Gazole records were parsed and 0 rejected.
  - Values were whole milli-euro strings in 2007-2021 and decimal euros in 2022-2025.
  - Yearly medians ranged from 990 to 1,862 milli-euros.
  - Records were merged per station by maj. No cross-file exact duplicates were found. 5,654 exact duplicates within a single file were kept.

  The census written before any samples gave a median station history of 929, below the 1,000 floor. The build therefore stopped with exit status 3 and wrote no samples. As the screener instructed, no station was filtered by length and stations, years and fuels were not concatenated or split to pass.
- Evidence: CENSUS stations=13963, total_values=19954042, median_history_length=929, p10=130, p25=379, p75=1963, p90=3788, min=1, max=10630, stations_below_1000=7305. Recent years contribute about 1.3-1.5M Gazole records across about 14k stations, roughly 100 updates per station per year.
- Logs: .data/logs/roulezeco_fr_station_gazole_price_history_u16/build.latest.log; .data/filtered/roulezeco_fr_station_gazole_price_history_u16/census.json; .data/pipeline/logs/roulezeco_fr_station_gazole_price_history_u16/download.20261216_054209.log
- Decision: Deferred. The recipe works end to end but fails the median floor on the current frozen archives.
- Retry conditions: Once the 2026 annual archive is frozen (its Last-Modified stops changing, expected in early January 2027), add it to sources.tsv with its size and SHA-256 and rerun build.sh unchanged. Proceed only if the census median, with no station filtering, is at least 1,000.
