# US EPA Clean Air Markets Program Data (CAMPD) Part 75 CEMS Hourly Emissions Bulk Files: Per-Generating-Unit Hourly Gross Electrical Load (Integer MW) of Fossil Power-Plant Units, One Unit-Year per Sample, Native Integer MW as UInt16

- Candidate id: `epa_campd_hourly_unit_gross_load_mw_u16`
- Width: uint16
- Quantity: Hourly gross electrical load (MW, reported integer) of one EGU (boiler / combustion turbine / combined-cycle unit) under the Acid Rain / CSAPR programs. Non-operating hours (Operating Time 0, blank load) are 0 MW. The series has zero runs (offline or peaker idle), capacity plateaus, ramps, minimum-load floors and start/stop cycles.
- Source: https://campd.epa.gov/data/bulk-data-files
- Resources: https://api.epa.gov/easey/bulk-files/emissions/hourly/state/emissions-hourly-2023-tx.csv, https://api.epa.gov/easey/bulk-files/emissions/hourly/state/emissions-hourly-2023-wy.csv, https://api.epa.gov/easey/bulk-files/emissions/hourly/state/emissions-hourly-2023-nd.csv, https://api.epa.gov/easey/bulk-files/emissions/hourly/state/emissions-hourly-2023-ia.csv, https://api.epa.gov/easey/bulk-files/emissions/hourly/state/emissions-hourly-2023-ok.csv, https://api.epa.gov/easey/bulk-files/emissions/hourly/state/emissions-hourly-2023-ri.csv
- License: US Government public domain (EPA data, 17 U.S.C. 105)
- License evidence: https://edg.epa.gov/EPA_Data_License.html
- License quote: Unless otherwise specified, all data produced by the U.S EPA is by default in the public domain and is not subject to domestic copyright protection under 17 U.S.C. § 105.
- Natural record: One generating unit (Facility ID + Unit ID) x one calendar year of hourly rows from the state-year bulk CSV, in Date/Hour order: 8760 (8784 in a leap year) gross-load values.
- Estimated samples: 1,200
- Estimated primary values: 10,500,000
- Estimated download bytes: 2,200,000,000
- Estimated primary bytes: 21,000,000
- Decode path: curl the state-year CSVs (plain text, about 230 B/row; bulk-files URLs are anonymous and need no api_key, while the listing endpoint does). Python csv.reader, group by (Facility ID, Unit ID), sort by Date/Hour, and map column 'Gross Load (MW)' with blank -> 0 and digits -> int. Reject any non-integer or >65535 value, then pack array('H').
- Novelty kind: new_modality
- Measurement type: power_plant_unit_hourly_gross_load
- Instrument line: EPA 40 CFR Part 75 CEMS / DAHS hourly unit-level reporting
- Archive collection: epa_campd_bulk_files
- Novelty evidence: There is no 'campd', 'gross load' or 'air markets' term match and no api.epa.gov URL in datasets/, registry, ledger or downstream (novelty.py --terms). The --url mode crashes on a malformed recipe URL ('Invalid IPv6 URL'), so I grepped manifests manually and found nothing. measurement_type power_plant_unit_hourly_gross_load has 0 members and archive epa_campd_bulk_files has 0. The nearest neighbours are different processes: grid_unit_scada_power (AEMO BESS 4-s f32) and energy_load_series (household/appliance demand).
- Homogeneity: One quantity (MW gross load), one unit, an integer-MW lattice and one Part 75 CEMS reporting process. Mixing baseload coal, cycling CCGT and peakers is legitimate within-regime diversity (all are dispatch MW). To avoid a fill warning, the builder may drop units with under ~10% operating hours (pure standby peakers) and state that filter. Use one reporting year (2023) for every state.
- Risks: 1) Extraction ratio is about 1% (2 B kept per ~230 B CSV row). The kept signal is raw per-unit hourly measurement, not an aggregate, and no anonymous leaner source exists because the API needs a key. Size the state set to the byte cap: national 2023 is about 4.8 GB, so a subset of about 2 GB (~1,000+ unit-years, ~20 MB primary) is realistic. 2) Integer-ness was verified on one Texas facility chunk only; some units may report decimals, so the builder must verify and reject or record any. 3) Bulk-file URLs could change year to year; pin by last-modified (TX 2023: 2024-10-01) and size. 4) Hourly integer MW with plateaus could sit near other piecewise dispatch series, but none is at 16 bits in the corpus.
- Probe evidence: Range GETs (1.5 KB) on the TX and quarterly 2023 files returned 206 with a CSV header: Facility ID, Unit ID, Date, Hour, Operating Time, 'Gross Load (MW)', ... HEAD sizes: TX 833,714,647 B, OK 163 MB, IA 90 MB, WY 73 MB, ND 53 MB, RI 24 MB, VT 6 MB. A 300 KB mid-file chunk (facility 34536) gave 943 rows with all non-blank loads integer (0, 12, 18, 25, 54, 87, 117, 120 ... plateau 120, floor 19), 85 distinct values, zlib 4.8x on u16. The listing endpoint camd-services/bulk-files returns 403 API_KEY_MISSING, but direct bulk-files downloads work anonymously.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_16bit/scout.20261216_100120_803651.jsonl`).
