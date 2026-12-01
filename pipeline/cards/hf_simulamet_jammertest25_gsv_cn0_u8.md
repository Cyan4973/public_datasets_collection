# GNSS NMEA Jammertest 2025 (SimulaMet, Hugging Face, CC BY 4.0): Per-Satellite GPS L1 Carrier-to-Noise Density (NMEA GSV SNR, integer dB-Hz) from Sierra Wireless 7455 Receiver Modules Under Live Jamming/Spoofing Trials, Andøya 2025, UInt8

- Candidate id: `hf_simulamet_jammertest25_gsv_cn0_u8`
- Width: uint8
- Quantity: Per-satellite received GNSS signal strength (carrier-to-noise density C/N0, integer dB-Hz, 15-60 observed) reported by the receiver in NMEA 0183 GSV sentences at about 1 Hz, including degradation and dropouts during scheduled jamming and spoofing tests
- Source: https://huggingface.co/datasets/SimulaMet/gnss-nmea-jammertest25
- Resources: https://huggingface.co/datasets/SimulaMet/gnss-nmea-jammertest25/resolve/main/constellation.csv, https://huggingface.co/datasets/SimulaMet/gnss-nmea-jammertest25/raw/main/README.md, https://huggingface.co/api/datasets/SimulaMet/gnss-nmea-jammertest25
- License: CC-BY-4.0
- License evidence: https://huggingface.co/datasets/SimulaMet/gnss-nmea-jammertest25/raw/main/README.md
- License quote: --- license: cc-by-4.0 ... pretty_name: GNSS Jamming and Spoofing Detection — Jammertest 2025 (README front matter; API cardData {'license': 'cc-by-4.0'})
- Natural record: One satellite pass as tracked by one receiver module: the time-ordered SNR series of one (module_id, system=GP, prn) between rise/set, split at reporting gaps longer than about 10 minutes. Expect hundreds of tracks of a few thousand to about 20k values each. Fallback: one sample per module per calendar day, epoch-major in native GSV order (only about 8-10 samples, about 200k values each).
- Estimated samples: 400
- Estimated primary values: 2,100,000
- Estimated download bytes: 111,329,822
- Estimated primary bytes: 2,100,000
- Decode path: curl the single pinned CSV (111,329,822 bytes, xet-backed resolve URL; one-byte range GETs work with -L). Python csv/str.split: columns ts,node_id,module_id,prn,elevation,azimuth,snr,system. Keep system=='GP' (GL is about 0.1% of rows), drop rows with empty snr (about 0.4%), assert float(snr) is integral and in 0..99, emit uint8. Group by (module_id, prn), sort by ts and split at gaps. Elevation (0-90, integer) can be an auxiliary series only.
- Novelty kind: new_source
- Measurement type: gnss_signal_strength
- Instrument line: Sierra Wireless AirPrime 7455 LTE/GNSS module NMEA 0183 GSV output (OpenWrt measurement node)
- Archive collection: huggingface_simulamet_jammertest25
- Novelty evidence: novelty.py --url/--terms gnss nmea snr jamming: no local or ledger match for this source or quantity. The only signal-strength family is downstream noaa_cors_signal_strength_f64 (64-bit, NOAA CORS RINEX S-observables, a different source and representation). --type gnss_signal_strength --archive huggingface_simulamet: 0 and 0. No GNSS C/N0 at 8 bits locally. Accepted GNSS-related recipes are carrier phase, clocks, ephemerides, RO excess phase and vessel tracks, all 64-bit floats. A new physical quantity at the width: received satellite signal strength under deliberate RF interference.
- Homogeneity: Single campaign (Jammertest 2025, 15-19 Sep 2025), single node (3102), one receiver model (Sierra Wireless AirPrime 7455 GNSS) via its NMEA interface. One unit and lattice (integer dB-Hz). Restrict to GPS (GP); drop the about 0.1% GLONASS rows. The two modules use two antenna configurations: same receiver, unit and scale, so they can be kept together (or keep module 1 only if a reviewer objects). Jamming episodes produce low or blank SNR stretches; these are part of the material, not a separate regime.
- Risks: (1) Modest volume: about 2.1 MB kept from 111 MB downloaded (whole population; no leaner source). (2) zlsim: the per-track series is fairly smooth (sampled H0 4.86 bits, delta entropy 1.74 bits, zlib ratio 0.30), so it could land near smooth 8-bit families (uscrn RH, fitbit HR, snotel depth, CML RSL). Jamming dropouts and the 15-60 dB-Hz bimodal structure should help. A quick zlsim probe on a few tracks before full build is advisable. (3) Only one node and 2 modules: sample count depends on pass splitting. Per-module-day records would give only about 8-10 samples. (4) The Hugging Face card is the only license statement (CC BY 4.0 front matter). The companion code repo is github.com/simula/icl-gnss26.
- Probe evidence: HF API: siblings constellation.csv (x-linked-size 111,329,822), gps.csv (150,955,436), license cc-by-4.0. Range GETs across 10 offsets (about 2 MB total): 37,962 rows; systems GP 37,913 / GL 49; node 3102 modules 1 and 2 roughly equal; dates 2025-09-15..18; 45 PRNs; 150 blank snr; snr integer-valued 15..60 (no fractional values); head row '2025-09-15 09:00:00.039,3102,1,03,52.0,126.0,36.0,GP'.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_8bit/scout.20261130_171251_439334.jsonl`).
