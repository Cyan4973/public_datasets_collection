# Pierre Auger Observatory Open Data Release 3: SD-1500 Vertical Cosmic-Ray Air-Shower Events, Water-Cherenkov Detector PMT FADC Traces (3 PMTs x 768 bins of 25 ns per Station, VEM-Peak Units), Float32

- Candidate id: `auger_opendata_sd1500_wcd_pmt_traces_f32`
- Width: float32
- Quantity: Calibrated surface-detector FADC traces. For every triggered water-Cherenkov station in an extensive-air-shower event, each of its three 9-inch PMTs gives 768 bins at 40 MHz of baseline-subtracted signal in VEM-peak units, published with 2-decimal precision. Station order and PMT 1-3 are kept as [stations,3,768] float32.
- Source: https://opendata.auger.org/data.php
- Resources: https://opendata.auger.org/display_selection.php?evsel=1&nbmin=&nbmax=&emin=&emax=&thetamin=&thetamax=&gpsmin=&gpsmax=, https://opendata.auger.org/releases/3/data/dataSD1500/Auger_070137858700.json, https://opendata.auger.org/releases/3/data/dataSD1500/Auger_083167191001.json, https://doi.org/10.5281/zenodo.10488964
- License: CC BY-SA 4.0
- License evidence: https://opendata.auger.org/
- License quote: 'Disclaimer The Open Data are released under the (CC BY-SA 4.0) International License. All datasets have a DOI that you are requested to cite...' DataCite for 10.5281/zenodo.10488964: rightsIdentifier 'cc-by-sa-4.0'.
- Natural record: One air-shower event (one Auger_<id>.json): all station PMT traces of that event, about 7 stations x 3 x 768 ≈ 16k values on average, up to ~40k for big events.
- Estimated samples: 1,200
- Estimated primary values: 19,400,000
- Estimated download bytes: 480,000,000
- Estimated primary bytes: 77,600,000
- Decode path: display_selection.php?evsel=1 returns JSON whose 'selection' HTML lists all 22,731 SD-1500 vertical event ids (regex evid=(\d+)). Take every ~19th id. curl https://opendata.auger.org/releases/3/data/dataSD1500/Auger_<id>.json (250-500 KB each). Python json gives stations[i].pmt1/pmt2/pmt3, lists of 768 floats; null or missing PMTs are skipped and recorded. Write struct '<768f' per PMT trace in station order. The sat flag and per-station signal stay in an auxiliary sidecar.
- Novelty kind: new_modality
- Measurement type: cosmic_ray_air_shower_fadc_trace
- Instrument line: auger_sd_water_cherenkov_3pmt_ub
- Archive collection: auger_open_data
- Novelty evidence: novelty.py --url opendata.auger.org/... : no matches. --terms 'Pierre Auger' 'surface detector' Auger 'air shower' FADC: no matches in recipes, registry, ledger or downstream. --type cosmic_ray_air_shower_fadc_trace and --archive auger_open_data: 0. The nearest types are scintillator_pmt_waveform (rodare CeBr3 u16 lab pulses) and particle_detector_pulse_height (LRO CRaTER u16). Neither is a ground-array cosmic-ray shower trace, and neither exists at 32 bits.
- Homogeneity: Use only the SD-1500 vertical dataset (evsel=1, zenith < 60°), UB electronics (40 MHz, 768 bins), release 3 Offline v3r99p1 reconstruction, and one unit (VEM peak, 2 decimals) for all traces. Inclined (evsel=2), SD-750 and hybrid/FD data are excluded as different selections. Saturated high-gain stations near the core are kept as published (flagged in auxiliary data), since they belong to the natural event.
- Risks: Values are the collaboration's published pseudo-raw calibrated form, (ADC-baseline)/VEM-peak rounded to 0.01, not integer ADC. That makes them a pinned published representation, but each PMT has its own quantisation step (e.g. 0.63/0.54/0.60), so baselines are tiny-alphabet lattices with large shower pulses. Byte gate: likely distinctive (sparse, bursty, low-cardinality baseline), but 2-decimal floats could sit near some downstream HEP feature columns. The Zenodo bulk zip (826 MB) is currently 403 from this network, so the recipe uses per-event GETs on opendata.auger.org (live, ~400 KB each); about 1,200 GETs is fine. CC BY-SA requires attribution and share-alike.
- Probe evidence: display_event.php?evid=70137858700 -> fname 'releases/3/data/dataSD1500/Auger_070137858700.json'. GET -> 200, 899,879 B, keys meta/info/flags/sdrec/stations, 17 stations, each with pmt1/pmt2/pmt3 lists of 768 (e.g. -0.46, 0.17, ...). display_selection.php?evsel=1 -> 200, 5.1 MB, count 22731. HEAD of 6 random events -> Content-Length 253,095-485,976. Event 083167191001: 7 stations, sat flag on 1, peak 377.9 VEM. Directory listing is 403, so no listing is needed. The site licence text was extracted from the index page.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_185015_862859.jsonl`).
