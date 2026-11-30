# US NRC Power Reactor Status Reports: Daily Reactor Power Level (percent of licensed thermal power) per Commercial Unit, 1999-2025, UInt8

- Candidate id: `nrc_power_reactor_daily_power_pct_u8`
- Width: uint8
- Quantity: Daily reported reactor power level as integer percent (0-100) of rated power for each US commercial nuclear power unit, from the NRC daily Power Reactor Status Report.
- Source: https://www.nrc.gov/documents-reports/document-collections/events-reports-associated-with/power-reactor-status-reports
- Resources: https://www.nrc.gov/documents-reports/document-collections/events-reports-associated-with/power-reactor-status-reports/1999/1999PowerStatus.txt, https://www.nrc.gov/documents-reports/document-collections/events-reports-associated-with/power-reactor-status-reports/2005/2005PowerStatus.txt, https://www.nrc.gov/documents-reports/document-collections/events-reports-associated-with/power-reactor-status-reports/2025/2025PowerStatus.txt, https://www.nrc.gov/documents-reports/document-collections/events-reports-associated-with/power-reactor-status-reports/PowerReactorStatusForLast365Days.txt
- License: US Government Work (public domain)
- License evidence: https://www.nrc.gov/about-nrc/site-disclaimer
- License quote: NRC's website constitutes a U.S. Government Work under federal copyright law and as such, it is not subject to copyright. It is freely available for non-exclusive rights in publication or reproduction for any purpose, in any form, and there are no restrictions on use.
- Natural record: One reactor unit's complete daily power-level history across the pinned yearly files 1999-2025 (pipe-delimited ReportDt|Unit|Power rows, unit names trimmed), sorted by date. Units operating over the whole period have ~10,000 values; shut-down and newer units are shorter.
- Estimated samples: 110
- Estimated primary values: 1,000,000
- Estimated download bytes: 65,000,000
- Estimated primary bytes: 1,000,000
- Decode path: curl the 27 yearly <YYYY>/<YYYY>PowerStatus.txt files (~1.3-2.5 MB each). Python splits lines on '|', strips unit-name padding, parses the date (%m/%d/%Y) and int power, groups by unit, sorts by date and writes bytes. Check on 2005: 37,960 rows, 104 units, every value an integer 0..100.
- Novelty kind: new_quantity
- Measurement type: power_plant_output_level
- Instrument line: nrc_daily_power_reactor_status_report
- Archive collection: nrc.gov
- Novelty evidence: novelty.py --url (nrc.gov power-reactor-status-reports) --terms nrc reactor nuclear: no URL match. Term hits are incidental: OWID energy mix (national f32 aggregates) and the 'nrc' substring in SNOTEL. The local and downstream corpora have no per-plant generation or power-level series. Read-only zlsim feature probe on 104 unit-year samples from 2005: nearest household_power_uci power_kitchen 0.101, cdr_seaice_conc 0.110, mitbih annotation codes 0.114, clearly novel on bytes.
- Homogeneity: One quantity (percent power), one reporting process (NRC daily status report), one fleet, and an integer-percent lattice throughout.
- Risks: Low entropy: in 2005, 77.9% of values are exactly 100 and 9.8% are 0 (outages), which trips the mode-dominance flag; the judge must accept full-power plateaus as the genuine regime. Total primary output is only ~1 MB with the entire population exhausted: above the floors, but small. Unit-name spellings change over the 27 years (e.g., renamed units), so the builder must normalize them or treat variants as separate records. The server ignores Range headers, so each (small) file is fetched whole.
- Probe evidence: HTTP 200 for the 1999 (2,519,760 B), 2005 (2,529,409 B) and 2025 (1,308,562 B) yearly files and for the last-365-days file. Yearly links 1999-2026 enumerated from the NRC index page. 2005 file parsed for the value distribution above. Public-domain statement fetched from the NRC site disclaimer.

Proposed by the autocollect scout on 2026-11-29 (transcript `.data/pipeline/logs/scout_8bit/scout.20261129_222904_792847.jsonl`).
