# Dutch Key Register of the Subsurface (BRO) Geotechnical Cone Penetration Tests: Electric-Cone Tip Resistance qc and Sleeve Friction fs Depth Profiles (ISO 22476-1, 2 cm steps, MPa), Float32

- Candidate id: `bro_cpt_iso22476_cone_resistance_f32`
- Width: float32
- Quantity: Cone tip resistance qc (MPa, 0.001 MPa resolution) and local sleeve friction fs (MPa), measured every ~2 cm of penetration by an electric piezocone pushed into Dutch soils. Values are decoded from the BRO CPT XML swe:values block (coneResistance and localFriction columns) and stored as float32. The -999999 sentinel rows are dropped and penetrationLength is kept as an auxiliary series.
- Source: https://publiek.broservices.nl/sr/cpt/v1/openapi.json
- Resources: https://publiek.broservices.nl/sr/cpt/v1/characteristics/searches, https://publiek.broservices.nl/sr/cpt/v1/objects/CPT000000225764, https://publiek.broservices.nl/sr/cpt/v1/objects/CPT000000050000, https://data.overheid.nl/dataset/82536-bro---geotechnisch-sondeeronderzoek--cpt--as-is
- License: CC0 1.0
- License evidence: https://data.overheid.nl/data/api/3/action/package_search?q=sondeeronderzoek
- License quote: data.overheid.nl CKAN record 'BRO - Geotechnisch sondeeronderzoek (CPT) as-is': license_id = http://creativecommons.org/publicdomain/zero/1.0/deed.nl, license_title = 'CC-0 (1.0)'. The parent record 'Basisregistratie Ondergrond (BRO) [DONL]' has license 'Publiek domein'.
- Natural record: One CPT sounding, i.e. one BRO object CPTxxxxxxxxxxxx: a single depth profile of about 1,000-2,000 rows at ~2 cm penetration steps. Per sounding, one qc sample and one fs sample.
- Estimated samples: 800
- Estimated primary values: 2,240,000
- Estimated download bytes: 280,000,000
- Estimated primary bytes: 8,960,000
- Decode path: curl POST JSON {registrationPeriod, area.boundingBox over NL} to /characteristics/searches. This returns broIds; a 2-day window gave 24, so roughly 4,000 per year. Then curl GET /objects/{broId}, which returns XML of 140-510 KB. Python stdlib re/xml.etree extracts cptcommon:values (tokenSeparator ',', blockSeparator ';', decimal '.'), maps column order from the fixed 25-field ConePenetrationTestResultRecord (index 0 penetrationLength, index 3 coneResistance, localFriction by its record position), drops -999999, and writes struct.pack('<f') arrays.
- Novelty kind: new_modality
- Measurement type: cone_penetration_test
- Instrument line: electric_piezocone_iso22476_1
- Archive collection: bro_publiek_broservices
- Novelty evidence: novelty.py --url publiek.broservices.nl: no URL matches. --terms broservices sondering: no matches. --terms cone penetration CPT: only unrelated physics 'ptcone' features downstream. --type cone_penetration_test and --archive bro_publiek_broservices: 0 members. The nearest existing type is snow_penetration_force (SnowMicroPen, downstream 16-bit int counts), which is a different medium, instrument and unit. No geotechnical in-situ soil penetration data exists at any width.
- Homogeneity: Restrict to one standard and one regime: cptStandard = ISO22476D1 (modern electric cones, 0.001 MPa qc lattice), qualityRegime IMBRO, registration year 2024 (or a pinned window). Older NEN5140 soundings (e.g. CPT000000150000) use a 0.1 MPa lattice and must be excluded as a different tick lattice. One series per quantity (qc, fs), never mixed. The natural depth-profile boundary is kept with no concatenation.
- Risks: Byte-gate risk is moderate. qc profiles are layered and spiky (sand vs clay jumps over 0.1-60 MPa), unlike smooth met series, but 3-decimal f32 lattice values could sit near other decimal-text f32 families (the dendrometer and sap-flux families passed). There is no bulk dump, so per-object GETs are needed (~350 KB each; 800 GETs is fine). The column index of localFriction must be taken from the record definition, not guessed. Some soundings lack fs; drop those from the fs series only. The licence evidence is the national open-data portal record, not the API itself.
- Probe evidence: GET /objects/CPT000000000001 -> 200, 138,730 B XML. CPT000000050000 -> 200, 335,949 B (1,928 rows, NEN3680). CPT000000150000 -> 200 (1,255 rows, NEN5140, 0.1 lattice). CPT000000225764 -> 200, 508,365 B (1,375 rows, ISO22476D1, qc 2.711, 2.692 ..., max 26.334 MPa). CPT000000250000 -> 400, so IDs run to about 225k+. POST /characteristics/searches with application/json for 2024-01-01..03 over the NL bbox -> 200, 24 broIds. The OpenAPI 3.1 spec is live at /sr/cpt/v1/openapi.json.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_185015_862859.jsonl`).
