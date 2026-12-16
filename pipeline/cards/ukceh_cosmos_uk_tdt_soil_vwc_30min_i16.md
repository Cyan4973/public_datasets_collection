# UKCEH COSMOS-UK Soil Moisture Network (OGL): 30-Minute In-Situ Volumetric Soil Water Content from Buried TDT (Time-Domain Transmissometry) Probes at 52 UK Sites, One Probe x Site-Year per Sample, Native 0.01 % Lattice as Int16

- Candidate id: `ukceh_cosmos_uk_tdt_soil_vwc_30min_i16`
- Width: int16
- Quantity: Volumetric water content (%) measured by the buried TDT probes (tdt1_vwc..tdt10_vwc, 10 cm and deeper) every 30 min. Stored as integer hundredths of a percent. The TDT permittivity conversion makes steps fall on a non-uniform quantization lattice (deltas of ±6, ±11, ±12, ±17, ±23 hundredths), with rain-driven jumps and slow drydowns.
- Source: https://catalogue.ceh.ac.uk/documents/e29d2d3b-8aaf-4b13-9577-5ca9b8215e73
- Resources: https://cosmos-api.ceh.ac.uk/collections/30M/locations, https://cosmos-api.ceh.ac.uk/collections/30M/locations/ALIC1?datetime=2021-01-01T00:00:00Z/2021-12-31T23:30:00Z&parameter-name=tdt1_vwc,tdt2_vwc&f=CSV
- License: Open Government Licence (OGL v3)
- License evidence: https://catalogue.ceh.ac.uk/documents/e29d2d3b-8aaf-4b13-9577-5ca9b8215e73
- License quote: The COSMOS-UK API provides public access to near real-time COSMOS-UK soil moisture and meteorological data and metadata at daily and sub-hourly resolutions. ... Data is freely available under an Open Government License (OGL).
- Natural record: One TDT probe at one site for one calendar year of 30-min readings: up to 17,520 values. Missing slots are dropped or recorded in the index (no fill padding).
- Estimated samples: 1,500
- Estimated primary values: 20,000,000
- Estimated download bytes: 200,000,000
- Estimated primary bytes: 40,000,000
- Decode path: curl the OGC-EDR location query per site-year (all tdtN_vwc parameters, f=CSV). It returns a ZIP holding one CSV with an 8-line metadata header (parameter-id/units) and then ISO-time rows. Use Python zipfile + csv and per column round(float(x)*100) -> int16, asserting that x has at most 2 decimals. The site list comes from /collections/30M/locations (52 sites, install dates in properties.datetime).
- Novelty kind: new_modality
- Measurement type: soil_moisture_insitu
- Instrument line: COSMOS-UK station Acclima TDT soil-moisture probes (buried profile)
- Archive collection: ukceh_cosmos_api
- Novelty evidence: There are no term matches for cosmos-uk, cosmos_uk or TDT soil moisture in recipes, registry, ledger or downstream. The only 'volumetric water' hit is esacci_sm_combined_daily_soil_moisture_f32, which is a satellite grid at 32 bits. measurement_type soil_moisture_insitu has 0 members and archive ukceh_cosmos_api has 0. The nearest in-pipeline series (NRCS SNOTEL SWE, USGS gage height, tide gauges) are different processes with uniform 0.1 / 0.01 lattices, not a TDT quantization ladder.
- Homogeneity: A single quantity (TDT VWC %), single sensor type, and an exact 0.01 % reporting lattice across all sites. Exclude STP soil temperature (it sometimes has 3 decimals, so it is a different lattice) and the CRNS-derived cosmos_vwc. Probes at different depths are the same quantity and sensor; the builder may keep only probes with ≥ ~50% annual coverage.
- Risks: 1) There are about 500 site-years, so the per-depth volume is modest (tens of MB). The builder should include all TDT probes rather than tdt1 only. 2) The API is near-real-time and data may be re-QC'd, so pin each response's sha256 and the date range, and use only complete past years (2014-2025). 3) Per-request rate behaviour on ~500-1000 calls has not been tested. A 1-year, 3-parameter request took a few seconds and returned 131 KB. 4) Slow soil series might still land near smooth i16 hydrology families; the TDT step ladder is the distinguishing feature.
- Probe evidence: GET /collections lists 30M and 1D collections with tdt1..tdt10_vwc, stp_tsoil*, etc. /collections/30M/locations returned 52 features (e.g. ALIC1 Alice Holt, 2015-03-06 to present). The ALIC1 2021 full-year CSV (131 KB zip) had 17,520 rows. tdt1_vwc: 2-decimal values (or 1 with trailing zero) only, range 24.23-53.15 %, 476 distinct, zlib 1.81x on int16, 7.7% zero deltas, top deltas ±6/±12/±18. tdt2_vwc: zlib 1.83x, deltas ±6/±11/±17/±23. stp_tsoil10 shows 3-decimal values, so it is excluded.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_16bit/scout.20261216_100120_803651.jsonl`).
