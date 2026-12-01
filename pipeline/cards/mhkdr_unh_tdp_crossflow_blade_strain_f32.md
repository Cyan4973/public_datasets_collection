# UNH/AMEC Tidal Turbine Deployment Platform (Memorial Bridge, Piscataqua River) Fall 2022: In-Situ Rotating-Blade Foil Strain-Gauge Microstrain of a 4-Blade Crossflow (H-Darrieus) Tidal Turbine, 8 Spanwise Gauges at 64 Hz, Float32

- Candidate id: `mhkdr_unh_tdp_crossflow_blade_strain_f32`
- Width: float32
- Quantity: Blade surface strain (microstrain) from 8 HBM 1-DY43-1.5/350 foil strain gauges along the span of one blade of a rotating New Energy EVG-025 crossflow tidal turbine (3.2 m rotor), digitized by a LORD V-Link-200 wireless node at 64 Hz. The signal is a rotor-periodic bending load modulated by tidal inflow and turbulence.
- Source: https://mhkdr.openei.org/submissions/569
- Resources: https://mhkdr.openei.org/files/569/Strain.zip, https://mhkdr.openei.org/files/569/STRAIN_READ_ME.txt, https://doi.org/10.15473/2481243
- License: CC-BY-4.0
- License evidence: https://mhkdr.openei.org/submissions/569
- License quote: "license": "https://creativecommons.org/licenses/by/4.0/" (schema.org JSON-LD on the MHKDR submission page; same mechanism the accepted GDR recipes pin in download.sh)
- Natural record: One strain gauge (SG1..SG8) over one continuous acquisition segment: a contiguous run of 64 Hz rows, split where the first-column epoch-ns timestamps show a gap. One sample per gauge per segment.
- Estimated samples: 150
- Estimated primary values: 155,000,000
- Estimated download bytes: 382,386,420
- Estimated primary bytes: 620,000,000
- Decode path: curl the 382 MB Strain.zip. It has two deflate members: Strain/SG1_4.csv (csz 191,673,999, usz 1,654,490,475, offset 0) and Strain/SG5_8.csv (csz 190,712,183, usz 1,624,905,148, offset 191,674,045). Stream-inflate with zlib.decompressobj(-15) and parse CSV lines 'timestamp_ns_as_float,g1,g2,g3,g4'. The header row is '1,2,3,4,5'. Each gauge value is converted with struct.pack('<f'). Values are exact multiples of 2^-12 microstrain with at most 19 significant bits, so the f32 round-trip is lossless; verify.sh should assert this. Segment on timestamp gaps. The timestamp is at most an auxiliary series.
- Novelty kind: new_modality
- Measurement type: turbine_blade_strain
- Instrument line: HBM 1-DY43-1.5/350 foil strain gauges + LORD MicroStrain V-Link-200 wireless node (64 Hz), UNH-MODAQ
- Archive collection: mhkdr_openei
- Novelty evidence: novelty.py --url https://mhkdr.openei.org/submissions/569 --terms 'blade strain' crossflow tidal mhkdr: no URL match and no recipe/registry/ledger/downstream match. Only unrelated 'tidal' term hits: lunar seismogram, EOT20 tide grids, MorphoDunes PIV. The vocabulary has no rotor/turbine blade strain type; the closest are distributed_strain_sensing (static fibre in a geothermal well) and borehole_strain. No marine-energy (MHKDR) archive in the corpus. zlsim feature pre-screen on 39,055 rows of the first inflated 3.3 MB: gauge col4 nearest is open_meteo_pressure_msl_f32 at 0.0555; gauge col1 nearest is downstream cms FatJet_area at 0.0392 (below 0.05 on features; compression axis untested).
- Homogeneity: Single instrument chain: identical HBM foil gauges, the same LORD V-Link-200 node and WSDA-2000 gateway, 64 Hz, unit microstrain, one turbine, one campaign (Oct-Dec 2022). Gauges differ only in spanwise position (0.11-1.59 m), which changes amplitude, not unit, lattice or process. The readme states the data are unfiltered and unprocessed.
- Risks: (1) Byte gate: one gauge probe is 0.039 from a CMS jet-area family on features alone. Lattice floats (2^-12 grid) could compress like other quantized-float families. (2) Width honesty: values are a fixed-point 2^-12 lattice printed as decimals. The publisher's form is calibrated float from the node and needs about 19 significant bits (more than u16), so f32 is natural, but a judge could argue for i32 codes. (3) Segment count is unknown until download. Each file spans about 85 h (about 19.6M rows at about 84 B/row); if recording is near-continuous, fall back to per-gauge per-UTC-day records with justification. (4) About 3.3 GB of CSV to inflate in pure Python: slow but bounded. (5) The same submission has Thrust/ADV/IMU zips; do not bundle them.
- Probe evidence: HEAD Strain.zip: 200, content-length 382386420. Central directory read via range GETs: 2 members as above. Range GET bytes 0-400000 and raw-inflate gave 3,296,150 bytes of CSV, e.g. '1.66638202103125e+18,-14.65478515625,28.74072265625,7.0830078125,-65.95458984375' (2022-10-21 UTC). STRAIN_READ_ME.txt fetched: HBM 1-DY43-1.5/350, 64 Hz, LORD V-Link-200, gauge positions, calibration tables. The submission JSON-LD license is CC BY 4.0. DOI 10.15473/2481243 resolves to submission 569. About 0.45 MB transferred.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_193849_805846.jsonl`).
