# Kansas Geological Survey 2024 LAS Archive: Wireline Natural Gamma-Ray (GR, API units) Borehole Well-Log Curves, One Curve per LAS File, Float32

- Candidate id: `kgs_las_gamma_ray_f32`
- Width: float32
- Quantity: Natural gamma-ray borehole log in API units (GR curve, unit GAPI/API) versus measured depth. Sampled mostly every 0.5 ft by operators' wireline service companies (Halliburton, ELI Wireline, etc.).
- Source: https://www.kgs.ku.edu/PRS/Scans/Log_Summary/index.html
- Resources: https://www.kgs.ku.edu/PRS/Scans/Log_Summary/2024.zip, https://www.kgs.ku.edu/PRS/Ora_Archive/ks_las_files.zip
- License: KGS Terms of Use (free reuse, redistribution and modification with attribution)
- License evidence: https://www.kgs.ku.edu/General/copyright.html
- License quote: The user is granted the right, without any fee or cost, to access, link to and use, publish, distribute, disseminate, transfer, or in any manner alter, modify, revise, copy, edit, or digitize this information. ... The user must include an appropriate citation crediting the source
- Natural record: One LAS 2.0 file, i.e. one logging run of one well, from 2024.zip: 3,810 deflated .las members, no nesting. Emit the GR curve column of the ~A block as one float32 series per file. Keep only files whose ~C block has mnemonic exactly 'GR' with unit GAPI or API. Trim the leading and trailing NULL (-999.25) runs, and dedupe byte-identical GR arrays, since duplicate LAS submissions exist.
- Estimated samples: 2,500
- Estimated primary values: 15,000,000
- Estimated download bytes: 852,819,087
- Estimated primary bytes: 60,000,000
- Decode path: curl 2024.zip (852,819,087 bytes, Last-Modified 2025-01-03; pin size and sha256). Stream it with stdlib zipfile and decode each member as latin-1 text. Parse ~W for NULL/STEP/WRAP and ~C for the curve order, find the GR index, then split the ~A rows on whitespace and convert with float() to '<f'. Handle WRAP YES by accumulating tokens until ncurves are read. Missing policy: drop the leading and trailing NULL runs. Interior NULLs either split into contiguous segments or exclude the file, as the builder chooses and documents. Depth is optional auxiliary metadata. Older archives (2020 and earlier) nest per-well zips; avoid them or unwrap them.
- Novelty kind: new_modality
- Measurement type: borehole_well_log
- Instrument line: Wireline natural gamma-ray logging tools (multi-vendor, LAS 2.0 digital logs)
- Archive collection: kgs.ku.edu/PRS/Scans/Log_Summary
- Novelty evidence: novelty.py --terms 'well log' / wellog / 'las 2.0' / resistivity / petrophys / kgs / 'kansas geological' found no match in recipes, registry, ledger or downstream. Note that 'gamma-ray' matches only Fermi/BATSE astrophysics, which is unrelated. The URL check on kgs.ku.edu found nothing. --type borehole_well_log and --archive kgs.ku.edu/PRS/Scans/Log_Summary both returned 0. The vocabulary has no subsurface borehole geophysics type; nearest are subbottom_reflection_trace and radargram, which are reflection seismics/radar, not in-hole nuclear logs.
- Homogeneity: One quantity (natural gamma, API units) and one state (Kansas wells logged and archived in 2024), so one regime: depth-indexed formation radioactivity. Other curves in the same files (resistivity, density, neutron porosity, SP, caliper) are excluded; each would be a separate family. Service companies and depth steps vary somewhat (mostly 0.5 ft), but the unit and physical meaning are identical.
- Risks: (1) Rights: these are operator-submitted logs republished by KGS under its terms of use. The grant is explicit and permissive, but the required citation text ends 'All Rights Reserved', which a strict judge may question. (2) Some LAS files may be curves digitized from raster logs rather than native digital acquisitions; this is still one regime but with a different smoothness. (3) The extraction ratio is moderate (about 850 MB of zip for about 60 MB kept) because the other curves are discarded. Absolute kept volume and sample count are large. (4) The GR-present fraction and the duplicate rate are estimates, since inner members were only inspected for the first file.
- Probe evidence: The index page lists 2024.zip (856 MB, 3,810 files) and the other years. The zip central directory read via range GETs gave 852,819,087 bytes and 3,810 entries, e.g. '1054146917.las' deflated 1.7 MB; 2025.zip has 2,715 entries and shows duplicate-size pairs. A range GET of the first 400 KB, inflated with zlib, shows a LAS 2.0 header with STRT 850 / STOP 4551.5 / STEP 0.5 FT / NULL -999.25 / SRVC ELI WIRELINE, curve list including 'GR.GAPI', and data rows with GR values like 66.7434. The 2020.zip sample (nested zip) showed Halliburton LAS with 'GR .api Gamma API' and about 7,100 depth rows. The KGS Terms of Use grant text was quoted from copyright.html.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_021312_741736.jsonl`).
