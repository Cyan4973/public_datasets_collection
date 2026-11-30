# ICOS ETC Davos (CH-Dav) Raw Eddy-Covariance 20 Hz Closed-Path LI-7200 CO2 Dry Mole Fraction (half-hour raw files, 12 days of 2025), Float32

- Candidate id: `icos_chdav_ec_raw_li7200_co2_dry_20hz_f32`
- Width: float32
- Quantity: CO2_DRY: in-situ CO2 dry mole fraction (µmol/mol) sampled at 20 Hz by the LI-7200 closed-path IRGA of the subalpine-spruce-forest eddy-covariance tower. This is the raw turbulent scalar signal before flux computation (about 6 significant digits, e.g. 423.458).
- Source: https://meta.icos-cp.eu/resources/cpmeta/etcEddyFluxRawSeriesCsv
- Resources: https://data.icos-cp.eu/objects/BVozyWrLC7crkt-qIhX-QAkC, https://data.icos-cp.eu/objects/2MHew72bQdMT04YSlySHsp0N, https://data.icos-cp.eu/objects/rzNeMOYiKlaroriUuM39168E, https://data.icos-cp.eu/objects/BNpi6ODDxLo2XCO-3wkx4gvc, https://data.icos-cp.eu/objects/slBk3dNlXAFNFD0QiE61lJ8s, https://data.icos-cp.eu/objects/iviP_6QVqXF521ak5nOMJhcV, https://data.icos-cp.eu/objects/W76FQyHWj40UU7oVHwdxdxNB, https://data.icos-cp.eu/objects/gsAUotCIwpj3eGDvxLl6JpiQ, https://data.icos-cp.eu/objects/7WOgxIqlRiv4XM5Di1fV60rR, https://data.icos-cp.eu/objects/lRp3H_5WZ2tYhPVJI5IdAx-K, https://data.icos-cp.eu/objects/L5yAqVdFNc3cdK7fFoW8s-IW, https://data.icos-cp.eu/objects/e59GFcWADt1WOXwd3uMMHkW5, https://meta.icos-cp.eu/sparql
- License: ICOS CCBY4 Data Licence (base licence CC BY 4.0)
- License evidence: https://data.icos-cp.eu/licence
- License quote: Object metadata (https://meta.icos-cp.eu/objects/J9JNDhnn7F_zC8AlCiNTalG5, JSON references.licence): {'baseLicence': 'https://creativecommons.org/licenses/by/4.0', 'name': 'ICOS CCBY4 Data Licence', 'url': 'http://meta.icos-cp.eu/ontologies/cpmeta/icosLicence', 'webpage': 'https://data.icos-cp.eu/licence'}
- Natural record: One ICOS ETC half-hourly raw file (CH-Dav_EC_YYYYMMDDhhmm_L01_F05.csv inside the daily zip). Each holds 36,000 rows at 20 Hz; the sample is its CO2_DRY column, in time order.
- Estimated samples: 576
- Estimated primary values: 20,736,000
- Estimated download bytes: 889,000,000
- Estimated primary bytes: 82,944,000
- Decode path: curl each object with the header 'Cookie: CpLicenseAcceptedFor=<id>'. This is anonymous: https://data.icos-cp.eu/licence_accept?ids=["<id>"] sets the same cookie and redirects. Daily zip, deflate. Python zipfile opens it, and csv.reader parses each half-hour CSV member, whose header is TIMESTAMP,U,V,W,T_SONIC,...,CO2,CO2_DRY,H2O,H2O_DRY,... Take column CO2_DRY and write struct.pack('<f'), keeping NaN or dropping it per a declared policy. Pure stdlib.
- Novelty kind: new_quantity
- Measurement type: eddy_covariance_raw_gas_concentration
- Instrument line: licor_li7200_closed_path_irga_icos_etc
- Archive collection: icos_carbon_portal
- Novelty evidence: novelty.py --url https://data.icos-cp.eu/objects/ --terms icos 'eddy covariance' 'co2 mole fraction': no URL matches and no registry, ledger or downstream hits. The 'icos' term hits are unrelated substrings. The only same-type family is tern_ozflux_l3_eddy_covariance_fluxes_f64 (64-bit, 30-min aggregated L3 fluxes). Nothing in the corpus holds raw 20 Hz turbulent gas-analyzer scalars. ICOS Carbon Portal has never been mined.
- Homogeneity: Single station (CH-Dav), single instrument chain (Gill sonic + LI-7200 closed-path), single file format (F05; all 12 chosen days are L01_F05) and one variable/unit (CO2_DRY µmol/mol at 20 Hz). The 12 days are the 15th of each month of 2025: seasonal range of one regime.
- Risks: Access needs the ICOS licence-acceptance cookie. It is a CC BY click-through with no account, verified anonymously (206 on a range GET with the cookie). The extraction ratio is poor: about 75 MB of ASCII per day for about 6.9 MB kept, but the absolute kept signal is large and no leaner source exists. Values ride a ~420 µmol/mol baseline with small fluctuations, so the exponent is constant. Whether the bytes differ from smooth existing f32 series is unproven; it is a raw 20 Hz turbulent signal, so likely distinct. Diagnostic NaN rows are possible. Do not add U/V/W from the same files as a separate family.
- Probe evidence: SPARQL https://meta.icos-cp.eu/sparql: 3,074 CH-Dav etcEddyFluxRawSeriesCsv daily archives (2018-05-29 to 2026-11-29). Listed all 12 2025-xx-15 object ids (57-78 MB each, about 889 MB total). Range GET 0-0 with the cookie on J9JNDhnn7F_zC8AlCiNTalG5 returned 206 application/zip, Content-Range 0-0/80062636. Zip central directory via range: 48 half-hour CSV members of ~7.86 MB each. Inflating the first member showed the header with CO2_DRY and 20 Hz timestamps (…000000.05, .10). The 2025-01-15 file has an identical header.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_025902_272402.jsonl`).
