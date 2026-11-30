# imec-IDLab (Ghent University) UWB TDoA Industrial Dataset, 'Racks' NLOS Run: Qorvo DW1000 Raw Channel-Impulse-Response Accumulator Taps (Interleaved Re/Im), Native Int16

- Candidate id: `imec_uwb_tdoa_racks_dw1000_cir_i16`
- Width: int16
- Quantity: Ultra-wideband channel impulse response: complex accumulator taps from the Qorvo DW1000 receiver for each received blink at each anchor, as a mobile robot drives a cluttered industrial lab. Native little-endian int16 real/imag pairs (300 complex taps = 600 int16 values per packet).
- Source: https://huggingface.co/datasets/iwine-ugent/uwb-positioning-datasets
- Resources: https://cloud.ilabt.imec.be/public.php/dav/files/7FpmH2WqGNYdjcE/processed.csv, https://cloud.ilabt.imec.be/index.php/s/7FpmH2WqGNYdjcE, https://huggingface.co/datasets/iwine-ugent/uwb-positioning-datasets/raw/main/README.md
- License: Apache-2.0 (declared by the data creators, iwine-ugent / imec-IDLab, on the dataset card that documents and links these files)
- License evidence: https://huggingface.co/datasets/iwine-ugent/uwb-positioning-datasets/raw/main/README.md
- License quote: license: apache-2.0 ... This repository offers multiple open source UWB Positioning Datasets, collected in two imec-IDLab, Ghent University testbeds ... UWB CIR Dataset for TDoA Correction and Fingerprinting ... Racks | 15 | 15505 | NLOS | [Download](https://cloud.ilabt.imec.be/index.php/s/7FpmH2WqGNYdjcE)
- Natural record: One TDoA superframe: a single tag blink as received by every anchor that logged it (rows sharing the 'superframe' value, ordered by anchor), giving about 6-15 CIRs x 600 int16 values (median about 4k values). README lists 15,505 superframes for Racks. Fallback: one per-anchor CIR sequence over the run (about 17 samples).
- Estimated samples: 15,505
- Estimated primary values: 60,000,000
- Estimated download bytes: 254,771,020
- Estimated primary bytes: 120,000,000
- Decode path: curl processed.csv from the Nextcloud public WebDAV endpoint (needs header 'X-Requested-With: XMLHttpRequest'; Range works; 254,771,020 bytes). Python csv module with a raised field_size_limit. Column 'cir' is a hex string of 2400 chars: bytes.fromhex(), then struct '<600h' gives 300 interleaved (re, im) int16 taps. Group rows by 'superframe' and emit an int16 LE sample per superframe. Keep anchor, fp_index and rxpacc as auxiliary metadata only.
- Novelty kind: new_modality
- Measurement type: uwb_channel_impulse_response
- Instrument line: qorvo_dw1000_wipos
- Archive collection: cloud.ilabt.imec.be/iwine-ugent
- Novelty evidence: novelty.py --url on the share and the HF card found no URL match (HF matches are host-only). The terms 'channel impulse', UWB and DW1000 have no hits; 'imec' hits only an unrelated Huawei latency recipe. The vocabulary has rf_iq_baseband (SigMF captures), fmcw_radar_adc, wifi_csi (int8 ESP32 subcarrier CSI) and rf_signal_strength (RSSI), but no UWB channel impulse response. That is a time-domain multipath profile of a 500 MHz-wide impulse radio, with a noise floor of about ±100, a first-path peak of up to about 16k, and multipath tails.
- Homogeneity: One run (Racks, NLOS), one hardware type (Wi-PoS / DW1000), one PHY configuration (channel 5, 110 kbps in the probed rows), and a fixed 300-tap window. Do not merge the LOS runs (Tour/Random/Grid), Racks 2, or the TWR datasets from the same project.
- Risks: License evidence is the HF card YAML (apache-2.0) written by the data creators; the Nextcloud share itself shows no license text. Per-packet CIRs (600 values) are below the 1,000-value median floor, so the superframe grouping (a single radio frame seen by the anchor array) must be argued as the natural record. Interleaved complex noise-like taps could look like existing ci16 IQ families (Crab giant pulse, V16 NB-IoT) in zlsim. The host is behind an imec AWS/Nextcloud stack, and the share token could change.
- Probe evidence: PROPFIND (Depth infinity, XHR header) on public.php/dav/files/7FpmH2WqGNYdjcE listed processed.csv 254,771,020 B, processed_full.csv 270,407,593 B, NUC.csv, gt.csv, dataset_information.txt. Range GET of the first 60 KB of processed.csv: header Logtime,...,superframe,anchor,...,fp_index,...,cir. 23 rows decoded, each cir 2400 hex chars = 600 int16, with ranges like -16462..6825 and -1365..3665, and fp_index about 740-751. dataset_information.txt shows 17 anchors and 141,630 rows after error drops.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_044817_292795.jsonl`).
